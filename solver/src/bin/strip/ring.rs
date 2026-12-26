//! Global search of one periodic cell. There is no vertical wall: x is taken
//! modulo the period, and the period itself is what Sparrow shrinks.
//! The answer is certified on the exact contours of three consecutive copies.
use super::outline::{Layout, bounds};
use super::polish::{Cell, circle_step, unroll};
use super::search::Model;
use super::{Pose, Request};
use anyhow::Result;
use jagua_rs::geometry::primitives::Rect;
use jagua_rs::probs::spp::entities::{SPPlacement, SPProblem, enable_ring};
use rand::{Rng, SeedableRng, rngs::Xoshiro256PlusPlus};
use sparrow::config::DEFAULT_SPARROW_CONFIG;
use sparrow::optimizer::{
    compress::compression_phase, explore::exploration_phase, separator::Separator,
};
use sparrow::sample::uniform_sampler::UniformBBoxSampler;
use sparrow::util::{listener::DummySolListener, terminator::BasicTerminator};
use std::io::Write;
use std::time::{Duration, Instant};

/// Least period that keeps the left/right order of every pair of images.
/// Difference constraints x_j >= x_i + w - k P, bisection on P.
fn compact(l: &Layout, p: &[Pose], period: f64, floor: f64) -> Option<(Vec<Pose>, f64)> {
    let n = p.len();
    let mut arcs = vec![];
    for i in 0..n {
        let ((x, y, d), a) = (p[i], l.shape(i));
        for j in 0..i {
            let ((z, t, r), b) = (p[j], l.shape(j));
            if y + a.h <= t || t + b.h <= y {
                continue;
            }
            for k in [-1., 0., 1.] {
                let (lo, hi) = bounds(
                    &a.slabs[(d == 180) as usize],
                    &b.slabs[(r == 180) as usize],
                    z - x + k * period,
                    t - y,
                    l.touch,
                );
                if lo.is_finite() {
                    arcs.push((i, j, lo, k));
                }
                if hi.is_finite() {
                    arcs.push((j, i, -hi, -k));
                }
            }
        }
    }
    let solve = |q: f64| {
        let mut x = vec![0f64; n];
        for _ in 0..=n {
            let mut moved = false;
            for &(i, j, w, k) in &arcs {
                let t = x[i] + w - k * q;
                if t > x[j] + 1e-10 {
                    x[j] = t;
                    moved = true;
                }
            }
            if !moved {
                return Some(x);
            }
        }
        None
    };
    let (mut lo, mut hi) = (floor, period * 1.002);
    let mut best = solve(hi)?;
    for _ in 0..34 {
        let m = (lo + hi) * 0.5;
        match solve(m) {
            Some(x) => {
                hi = m;
                best = x;
            }
            None => lo = m,
        }
    }
    Some((
        p.iter()
            .zip(best)
            .map(|(&(_, y, d), x)| (x.rem_euclid(hi), y, d))
            .collect(),
        hi,
    ))
}

/// f32 search result -> layout certified on the exact contours of three copies, then LP compaction.
pub(super) fn certify(
    l: &Layout,
    p: Vec<Pose>,
    period: f64,
    end: Instant,
) -> Result<Option<(Vec<Pose>, f64)>> {
    let req = l.req;
    let n = p.len();
    let triple = Request {
        width: req.width,
        seconds: 0.,
        threads: 1,
        seed: 0,
        shapes: req.shapes.clone(),
        items: req.items.repeat(3),
        initial: None,
    };
    let mut triple = Layout::new(&triple)?;
    triple.touch = l.touch;
    let flat = (0..n).map(|i| l.shape(i).area).sum::<f64>() / req.width;
    let maxw = (0..n).map(|i| l.shape(i).w).fold(0., f64::max);
    let floor = flat.max(maxw);
    let good = |p: &[Pose], q: f64| triple.feasible(&unroll(l, p, q, 3));
    let Some((mut p, mut period)) = compact(l, &p, period, floor) else {
        return Ok(None);
    };
    if !good(&p, period) {
        return Ok(None);
    }
    let cells: Vec<[Vec<Cell>; 2]> = l
        .shapes
        .iter()
        .map(|s| [false, true].map(|t| Cell::edges(s, t)))
        .collect();
    let mut tau = (req.width / 38.).min(period / 12.);
    for _ in 0..30 {
        let t = tau.min((period - maxw) / 4.);
        let limit = (period - flat).min(period - maxw - 2. * t).min(6. * t);
        if Instant::now() >= end || t < 1e-4 || limit < 1e-5 {
            break;
        }
        let Some((q, next)) = circle_step(l, &p, &cells, period, t, limit, end) else {
            break;
        };
        let Some((q, next)) = compact(l, &q, next, floor) else {
            break;
        };
        if next >= period - 1e-6 || !good(&q, next) {
            break;
        }
        if period - next < t * 0.06 {
            tau *= 0.5;
        }
        (p, period) = (q, next);
    }
    Ok(Some((p, period)))
}

pub fn run(req: &Request, sink: &mut dyn Write) -> Result<()> {
    let start = Instant::now();
    let end = start
        .checked_add(Duration::try_from_secs_f64(req.seconds)?)
        .ok_or_else(|| anyhow::anyhow!("invalid ring deadline"))?;
    let l = Layout::new(req)?;
    let n = req.items.len();
    let flat = (0..n).map(|i| l.shape(i).area).sum::<f64>() / req.width;
    let maxw = (0..n).map(|i| l.shape(i).w).fold(0., f64::max);
    enable_ring();
    let model = Model::new(&l, end, false)?;
    let mut rng = Xoshiro256PlusPlus::seed_from_u64(req.seed);
    let (mut expl, mut cmpr) = (
        DEFAULT_SPARROW_CONFIG.expl_cfg,
        DEFAULT_SPARROW_CONFIG.cmpr_cfg,
    );
    for cfg in [&mut expl.separator_config, &mut cmpr.separator_config] {
        cfg.max_threads = 1;
        cfg.n_workers = 1;
        cfg.iter_no_imprv_limit = 100;
        cfg.strike_limit = 3;
    }
    let mut record = f64::INFINITY;
    while end.saturating_duration_since(Instant::now()).as_secs_f64() > 0.3 {
        let t0 = Instant::now();
        let stop = end - Duration::from_millis(100);
        let split = t0 + stop.saturating_duration_since(t0).mul_f64(0.8);
        // Overlapping uniform start at 72 %: the separator does the rest.
        let mut prob = SPProblem::new(model.instance.clone())?;
        prob.change_strip_width((flat / 0.72).max(maxw * 1.001) as f32)?;
        let ext = prob.layout().container().outer_cd().bbox();
        for (idx, copies) in model.slots.iter().enumerate() {
            let item = model.instance.item(idx).clone();
            let pose = UniformBBoxSampler::new(
                Rect {
                    x_min: 0.,
                    x_max: ext.x_max / 4.,
                    ..ext
                },
                &item,
                ext,
            );
            let pose = pose.ok_or_else(|| anyhow::anyhow!("piece does not fit"))?;
            for _ in copies {
                prob.place_item(SPPlacement {
                    item_idx: idx,
                    d_transf: pose.sample(&mut rng),
                });
            }
        }
        let mut sep = Separator::new(
            prob,
            Xoshiro256PlusPlus::seed_from_u64(rng.next_u64()),
            expl.separator_config,
        );
        let mut best = None;
        for (step, fails) in [(0.01, Some(1)), (0.003, Some(2)), (0.001, None)] {
            expl.shrink_step = step;
            expl.max_conseq_failed_attempts = fails;
            let mut found = exploration_phase(
                &mut sep,
                &mut DummySolListener,
                &BasicTerminator {
                    timeout: Some(split),
                },
                &expl,
            );
            // Entry 0 is the start itself, which may still overlap.
            if found.len() > 1 {
                best = found.pop();
            } else if best.is_none() && sep.ct.get_total_loss() == 0. {
                // The starting width can already be at the lower bound.
                best = Some(sep.prob.save());
            }
            if let Some(b) = &best {
                sep.change_strip_width(b.strip_width(), None)?;
                sep.rollback(b, None);
            }
        }
        let Some(mut sol) = best else { continue };
        cmpr.time_limit = stop.saturating_duration_since(Instant::now());
        sol = compression_phase(
            &mut sep,
            &sol,
            &mut DummySolListener,
            &BasicTerminator {
                timeout: Some(stop),
            },
            &cmpr,
        );
        let Some(mut p) = model.extract(&l, &sol) else {
            continue;
        };
        for (i, q) in p.iter_mut().enumerate() {
            q.1 = q.1.clamp(0., (req.width - l.shape(i).h).max(0.));
        }
        let raw = f64::from(sol.strip_width());
        let Some((p, period)) = certify(&l, p, raw, end)? else {
            continue;
        };
        if period < record {
            record = period;
            let one = unroll(&l, &p, period, 1);
            let line = serde_json::json!({"period": period, "span": l.length(&one), "u": 100. * flat / period, "t": start.elapsed().as_secs_f64(), "poses": one});
            writeln!(sink, "{line}")?;
            sink.flush()?;
        }
    }
    Ok(())
}
