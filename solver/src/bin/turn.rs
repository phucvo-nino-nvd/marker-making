//! Warm-start a continuous-rotation strip search. The input/output poses give
//! the lower left of the rotated bounding box and a counterclockwise angle.
//! Strip's exact horizontal compactor sees the already rotated f64 contours.
#[allow(dead_code)]
#[path = "strip/outline.rs"]
mod outline;

use anyhow::{Result, ensure};
use jagua_rs::geometry::{DTransformation, shape_modification::ShapeModifyConfig};
use jagua_rs::io::ext_repr::{ExtItem, ExtOrientation, ExtRotation, ExtSPolygon, ExtShape};
use jagua_rs::io::import::Importer;
use jagua_rs::probs::spp::entities::{SPInstance, SPPlacement, SPProblem, SPSolution, Strip};
use rand::{SeedableRng, rngs::Xoshiro256PlusPlus};
use serde::Deserialize;
use sparrow::config::DEFAULT_SPARROW_CONFIG;
use sparrow::optimizer::{
    compress::compression_phase, explore::exploration_phase, separator::Separator,
};
use sparrow::util::listener::{DummySolListener, ReportType, SolutionListener};
use sparrow::util::terminator::BasicTerminator;
use std::io::{self, Write};
use std::time::{Duration, Instant};

type Point = [f64; 2];
type Placement = (f64, f64, f64);
type Pose = (f64, f64, i16);

// Layout's fixed-orientation input. Each copy gets its own rotated polygon.
struct Request {
    width: f64,
    shapes: Vec<Vec<Point>>,
    items: Vec<(usize, i16)>,
}

#[derive(Deserialize)]
struct Search {
    width: f64,
    length: f64,
    seconds: f64,
    threads: usize,
    seed: u64,
    shapes: Vec<Vec<Point>>,
    // All copies of one size and piece ID share the same pre-rotated template.
    #[serde(default)]
    fixed_angles: Vec<bool>,
    items: Vec<usize>,
    initial: Vec<Placement>,
}

// Keep f32 edge contacts away from the wall and pad pairs by 0.008 mm.
// Wall padding is removed before clamping and checking the real fabric.
const BORDER: f64 = 0.01;

fn rotated(shape: &[Point], angle: f64) -> (Vec<Point>, Point) {
    let (s, c) = angle.to_radians().sin_cos();
    let mut low = [f64::INFINITY; 2];
    let points = shape.iter().map(|&[x, y]| {
        let p = [c * x - s * y, s * x + c * y];
        low[0] = low[0].min(p[0]);
        low[1] = low[1].min(p[1]);
        p
    }).collect();
    (points, low)
}

// Translate between jagua's centered item and our bounding-box origin.
fn offset(low: Point, pre: (f32, f32), angle: f64) -> Point {
    let (s, c) = angle.to_radians().sin_cos();
    let (u, v) = (f64::from(pre.0), f64::from(pre.1));
    [low[0] + c * u - s * v - BORDER, low[1] + s * u + c * v - BORDER]
}

struct Stream<'a> {
    req: &'a Search,
    slots: Vec<Vec<usize>>,
    best: f64,
    next_check: Instant,
}

impl Stream<'_> {
    fn consider(&mut self, poses: &[Placement]) -> Result<()> {
        let fixed = Request {
            width: self.req.width,
            shapes: self.req.items.iter().zip(poses)
                .map(|(&idx, &(_, _, angle))| rotated(&self.req.shapes[idx], angle).0)
                .collect(),
            items: (0..poses.len()).map(|i| (i, 0)).collect(),
        };
        let layout = outline::Layout::new(&fixed)?;
        let mut p: Vec<Pose> = poses.iter().map(|&(x, y, _)| (x, y, 0)).collect();
        ensure!(layout.normalize(&mut p), "invalid placement");
        if let Some(q) = layout.compact(&p)
            && layout.length(&q) <= layout.length(&p) && layout.feasible(&q)
        {
            p = q;
        }
        let length = layout.length(&p);
        if length + 1e-5 < self.best && layout.feasible(&p) {
            let result: Vec<_> = p.iter().zip(poses)
                .map(|(&(x, y, _), &(_, _, angle))| (x, y, angle))
                .collect();
            let mut stdout = io::stdout().lock();
            serde_json::to_writer(&mut stdout, &result)?;
            stdout.write_all(b"\n")?;
            stdout.flush()?;
            self.best = length;
        }
        Ok(())
    }
}

impl SolutionListener for Stream<'_> {
    fn report(&mut self, kind: ReportType, sol: &SPSolution) {
        if !matches!(kind, ReportType::ExplFeas | ReportType::CmprFeas | ReportType::Final)
            || (kind != ReportType::Final && Instant::now() < self.next_check)
        {
            return;
        }
        self.next_check = Instant::now() + Duration::from_millis(80);
        let mut cursor = vec![0; self.slots.len()];
        let mut poses = vec![(0., 0., 0.); self.req.items.len()];
        for placed in sol.layout_snapshot().placed_items().values() {
            let k = placed.item().idx();
            let i = self.slots[k][cursor[k]];
            cursor[k] += 1;
            let trans = placed.d_transf();
            let angle = f64::from(trans.rotation()).to_degrees().rem_euclid(360.);
            let (_, low) = rotated(&self.req.shapes[k], angle);
            let pre = placed.item().shape_orig().pre_transform.translation();
            let [dx, dy] = offset(low, pre, angle);
            let (x, y) = trans.translation();
            poses[i] = (f64::from(x) + dx, f64::from(y) + dy, angle);
        }
        if cursor.iter().zip(&self.slots).all(|(&n, ids)| n == ids.len()) {
            // The f64 check may reject a near-contact after f32 conversion.
            let _ = self.consider(&poses);
        }
    }
}

fn main() -> Result<()> {
    let req: Search = serde_json::from_reader(io::stdin().lock())?;
    ensure!(req.items.len() == req.initial.len() && !req.items.is_empty(), "invalid manifest");
    ensure!(req.fixed_angles.is_empty() || req.fixed_angles.len() == req.shapes.len(), "invalid angle flags");
    let end = Instant::now() + Duration::try_from_secs_f64(req.seconds)?;
    let mut slots = vec![Vec::new(); req.shapes.len()];
    for (i, &k) in req.items.iter().enumerate() {
        ensure!(k < slots.len(), "unknown shape");
        slots[k].push(i);
    }
    let mut stream = Stream { req: &req, slots, best: req.length, next_check: Instant::now() };
    let _ = stream.consider(&req.initial);

    let mut cfg = DEFAULT_SPARROW_CONFIG;
    cfg.cde_config.item_surrogate_config.n_pole_limits = [(20, 0.), (12, 0.75), (6, 0.85)];
    let importer = Importer::new(cfg.cde_config, None, None).with_min_item_separation(0.008)?;
    let mut items = Vec::new();
    for (k, points) in req.shapes.iter().enumerate() {
        if Instant::now() >= end {
            return Ok(());
        }
        let ext = ExtItem {
            id: k as u64,
            shape: ExtShape::SimplePolygon(ExtSPolygon(
                points.iter().map(|&[x, y]| (x as f32, y as f32)).collect(),
            )),
            orientation: ExtOrientation {
                rotation: if req.fixed_angles.get(k) == Some(&true) {
                    ExtRotation::Discrete { angles: vec![0.] }
                } else {
                    ExtRotation::Continuous {}
                },
                reflection_axes: vec![],
            },
            min_quality: None,
        };
        items.push((importer.import_item(&ext, k)?, stream.slots[k].len()));
    }
    let base = Strip::new(
        (req.width + 2. * BORDER) as f32,
        cfg.cde_config,
        ShapeModifyConfig::default(),
        (req.length * 1.0005 + 2. * BORDER) as f32,
    )?;
    let mut prob = SPProblem::new(SPInstance::new(items, base))?;
    for (&k, &(x, y, angle)) in req.items.iter().zip(&req.initial) {
        let (_, low) = rotated(&req.shapes[k], angle);
        let pre = prob.instance().item(k).shape_orig().pre_transform.translation();
        let [dx, dy] = offset(low, pre, angle);
        prob.place_item(SPPlacement {
            item_idx: k,
            d_transf: DTransformation::new(
                angle.to_radians() as f32,
                (((x - dx) * 1.0005) as f32, (y - dy) as f32),
            ),
        });
    }

    let mut expl = cfg.expl_cfg;
    expl.shrink_step = 0.0015;
    expl.max_conseq_failed_attempts = Some(4);
    expl.separator_config.max_threads = req.threads.clamp(1, 2);
    expl.separator_config.n_workers = expl.separator_config.max_threads;
    expl.separator_config.iter_no_imprv_limit = 70;
    expl.separator_config.strike_limit = 2;
    let mut sep = Separator::new(prob, Xoshiro256PlusPlus::seed_from_u64(req.seed), expl.separator_config);
    let term = BasicTerminator { timeout: Some(end) };
    if sep.ct.get_total_loss() != 0. {
        let (sol, ct) = sep.separate(&term, &mut DummySolListener);
        if ct.get_total_loss() != 0. {
            return Ok(());
        }
        sep.rollback(&sol, None);
    }
    let now = Instant::now();
    let split = now + end.saturating_duration_since(now).mul_f64(0.8);
    let solutions = exploration_phase(
        &mut sep, &mut stream, &BasicTerminator { timeout: Some(split) }, &expl,
    );
    let mut best = solutions.into_iter().last().unwrap();
    let mut cmpr = cfg.cmpr_cfg;
    cmpr.time_limit = end.saturating_duration_since(Instant::now());
    if !cmpr.time_limit.is_zero() {
        best = compression_phase(&mut sep, &best, &mut stream, &term, &cmpr);
    }
    stream.report(ReportType::Final, &best);
    Ok(())
}
