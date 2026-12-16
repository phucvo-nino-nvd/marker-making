//! Fixed-work harness for the T18 schema-1 replay corpus, absent from production builds.
use crate::engine::{Engine, EngineConfig};
use crate::problem::Problem;
use anyhow::{Result, ensure};
use jagua_rs::geometry::DTransformation;
use jagua_rs::probs::spp::entities::{SPPlacement, SPProblem, SPSolution};
use rand::{SeedableRng, rngs::Xoshiro256PlusPlus};
use serde::Deserialize;
use serde_json::json;
use sparrow::optimizer::separator::{FusionMode, Separator};
use sparrow::quantify::tracker::CTEntry;
use sparrow::util::listener::{ReportType, SeparationProgress, SolutionListener};
use sparrow::util::terminator::Terminator;
use std::cell::Cell;
use std::fs::File;
use std::io::BufReader;
use std::path::Path;
use std::time::{Duration, Instant};

#[derive(Deserialize)]
struct Contact {
    i: usize,
    j: Option<usize>,
    loss: f32,
    weight: f32,
}

#[derive(Deserialize)]
struct Pose {
    item: usize,
    rotation: f32,
    translation: (f32, f32),
}

#[derive(Deserialize)]
struct State {
    schema: u32,
    input: String,
    trial_width: f32,
    target_width: f32,
    poses: Vec<Pose>,
    entries: Vec<Contact>,
    total_loss: f32,
    master_rng: Xoshiro256PlusPlus,
    worker_rngs: Vec<Xoshiro256PlusPlus>,
}

// Both callbacks run on the separator's master thread. Fusion can poll kill()
// mid-iteration, so count only completed progress reports, never polls.
struct Budget {
    completed: Cell<usize>,
    limit: usize,
}

impl Terminator for Budget {
    fn kill(&self) -> bool { self.completed.get() >= self.limit }
    fn new_timeout(&mut self, _: Duration) { unreachable!("fixed-work replay") }
    fn timeout_at(&self) -> Option<jagua_rs::Instant> { None }
}

struct Trace<'a> {
    budget: &'a Budget,
    losses: Vec<u32>,
}

impl SolutionListener for Trace<'_> {
    fn report(&mut self, _: ReportType, _: &SPSolution) {}
    fn report_separation_progress(&mut self, progress: SeparationProgress) {
        self.budget.completed.set(progress.iteration);
        self.losses.push(progress.min_loss.to_bits());
    }
}

fn layout_bits(sol: &SPSolution) -> Vec<(usize, u32, u32, u32)> {
    sol.layout_snapshot().placed_items().values().map(|placed| {
        let dt = placed.d_transf();
        let (x, y) = dt.translation();
        (placed.item().idx(), dt.rotation().to_bits(), x.to_bits(), y.to_bits())
    }).collect()
}

pub fn run() -> Result<()> {
    let args: Vec<_> = std::env::args().skip(2).collect();
    ensure!(args.len() == 4 && args[3] == "saved",
            "usage: nest --replay INSTANCE STATE ITERATIONS saved");
    let input = Path::new(&args[0]);
    let limit: usize = args[2].parse()?;
    let state: State = serde_json::from_reader(BufReader::new(File::open(&args[1])?))?;
    ensure!(state.schema == 1 && input.file_stem().and_then(|s| s.to_str()) == Some(&state.input),
            "schema or garment mismatch");
    let engine = Engine::new(&Problem::load(input)?, EngineConfig {
        threads: 2, rot_rect: true, rot_step: 90.0,
        fusion: FusionMode::Apply, pool_fusion: FusionMode::Apply, ..EngineConfig::default()
    })?;
    ensure!(engine.target_width.to_bits() == state.target_width.to_bits(), "target mismatch");
    let mut prob = SPProblem::new(engine.instance.clone())?;
    prob.change_strip_width(state.trial_width)?;
    for pose in state.poses {
        ensure!(pose.item < engine.instance.items.len(), "unknown item");
        prob.place_item(SPPlacement {item_idx: pose.item,
            d_transf: DTransformation::new(pose.rotation, pose.translation)});
    }
    let mut sep = Separator::new(prob, Xoshiro256PlusPlus::seed_from_u64(0), engine.sep_config());
    ensure!(sep.workers.len() == state.worker_rngs.len(), "worker count mismatch");
    sep.rng = state.master_rng;
    for (worker, rng) in sep.workers.iter_mut().zip(state.worker_rngs) {
        worker.rng = rng;
    }
    let unit = CTEntry {loss: 0.0, weight: 1.0};
    sep.ct.container_collisions.fill(unit);
    sep.ct.pair_collisions.data.fill(unit);
    for entry in state.entries {
        ensure!(entry.i < sep.ct.size && entry.j.is_none_or(|j| j < sep.ct.size && j != entry.i),
                "invalid contact index");
        let contact = CTEntry {loss: entry.loss, weight: entry.weight};
        match entry.j {
            Some(j) => sep.ct.pair_collisions[(entry.i, j)] = contact,
            None => sep.ct.container_collisions[entry.i] = contact,
        }
    }
    ensure!(sep.ct.get_total_loss().to_bits() == state.total_loss.to_bits(), "restored loss mismatch");
    let budget = Budget {completed: Cell::new(0), limit};
    let mut trace = Trace {budget: &budget, losses: Vec::with_capacity(limit.saturating_add(1))};
    let start = Instant::now();
    let (best, tracker) = sep.separate(&budget, &mut trace);
    let elapsed_ns = start.elapsed().as_nanos() as u64;
    let live = sep.prob.save();
    println!("{}", json!({
        "elapsed_ns": elapsed_ns,
        "identity": {
            "iterations": budget.completed.get(), "loss_trace": trace.losses,
            "best": layout_bits(&best), "best_loss": tracker.get_total_loss().to_bits(),
            "live": layout_bits(&live), "live_loss": sep.ct.get_total_loss().to_bits(),
            "width": best.strip_width().to_bits(), "live_width": live.strip_width().to_bits()
        }
    }));
    Ok(())
}
