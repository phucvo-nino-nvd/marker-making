//! Search a fixed manifest of pieces using discrete rotations only. All
//! placements transferred between f32 search and f64 validation are defined
//! by their bounding-box origins, even when a shape has several copies.
use super::{Layout, Pose, Results};
use anyhow::{Result, ensure};
use jagua_rs::geometry::{DTransformation, shape_modification::ShapeModifyConfig};
use jagua_rs::io::ext_repr::{ExtItem, ExtOrientation, ExtRotation, ExtSPolygon, ExtShape};
use jagua_rs::io::import::Importer;
use jagua_rs::probs::spp::entities::{SPInstance, SPPlacement, SPProblem, SPSolution, Strip};
use rand::{Rng, RngExt, SeedableRng, rngs::Xoshiro256PlusPlus};
use sparrow::config::DEFAULT_SPARROW_CONFIG;
use sparrow::eval::{lbf_evaluator::LBFEvaluator, sample_eval::SampleEval};
use sparrow::optimizer::{
    compress::compression_phase, explore::exploration_phase, separator::Separator,
};
use sparrow::sample::search::search_placement;
use sparrow::util::listener::{DummySolListener, ReportType, SolutionListener};
use sparrow::util::terminator::BasicTerminator;
use std::collections::BTreeMap;
use std::time::{Duration, Instant};

// Extra border only for f32 contact with the wall. There is no pairwise gap.
pub(super) const BORDER: f64 = 0.002;

pub(super) struct Model {
    pub(super) instance: SPInstance,
    pub(super) slots: Vec<Vec<usize>>,
}

impl Model {
    pub(super) fn new(layout: &Layout, deadline: Instant, strict: bool) -> Result<Self> {
        let mut cfg = DEFAULT_SPARROW_CONFIG;
        // Additional surrogate circles are expensive to compute for narrow
        // curved pieces. Exact polygons still determine legal placements.
        cfg.cde_config.item_surrogate_config.n_pole_limits = [(20, 0.), (12, 0.75), (6, 0.85)];
        let mut groups = BTreeMap::<(usize, i16), Vec<usize>>::new();
        for (i, &key) in layout.req.items.iter().enumerate() {
            groups.entry(key).or_default().push(i);
        }
        // Calling import_item directly keeps import sequential. import_instance
        // would also start a machine-wide Rayon pool, outside our CPU quota.
        let importer = Importer::new(
            cfg.cde_config,
            if strict {
                None
            } else {
                cfg.poly_simpl_tolerance
            },
            None,
        );
        // The full-height divider of a tile must keep its exact outline: 0.1 % of its large area is a whole millimetre of border.
        let periodic = jagua_rs::probs::spp::entities::ring();
        let exact = Importer::new(cfg.cde_config, None, None);
        let mut items = Vec::new();
        let mut slots = Vec::new();
        let mut width = 0.;
        let mut area = 0.;
        for (idx, ((shape, angle), copies)) in groups.into_iter().enumerate() {
            let s = &layout.shapes[shape];
            ensure!(
                s.area > 1e-5 * (s.w * s.w + s.h * s.h),
                "narrow contour below f32 import resolution"
            );
            let angles = if angle == -1 {
                vec![0., 180.]
            } else {
                vec![angle as f32]
            };
            let inner;
            let points = if periodic && strict && s.h < layout.req.width - 1. {
                inner = super::price::shrink(&s.points, 0.0015);
                &inner
            } else {
                &s.points
            };
            let ext = ExtItem {
                id: idx as u64,
                shape: ExtShape::SimplePolygon(ExtSPolygon(
                    points.iter().map(|&[x, y]| (x as f32, y as f32)).collect(),
                )),
                orientation: ExtOrientation {
                    rotation: ExtRotation::Discrete { angles },
                    reflection_axes: vec![],
                },
                min_quality: None,
            };
            ensure!(Instant::now() < deadline, "import budget exhausted");
            let item = if periodic && s.h > layout.req.width - 1. {
                &exact
            } else {
                &importer
            }
            .import_item(&ext, idx)?;
            width = f64::max(width, s.w);
            area += s.area * copies.len() as f64;
            items.push((item, copies.len()));
            slots.push(copies);
        }
        let height = layout.req.width;
        let base = Strip::new(
            (height + 2. * BORDER) as f32,
            cfg.cde_config,
            ShapeModifyConfig::default(),
            (width.max(area / height) * 1.05 + 2. * BORDER) as f32,
        )?;
        Ok(Self {
            instance: SPInstance::new(items, base),
            slots,
        })
    }

    pub(super) fn extract(&self, layout: &Layout, sol: &SPSolution) -> Option<Vec<Pose>> {
        let mut cursor = vec![0; self.slots.len()];
        let mut p = vec![(0., 0., -1); layout.req.items.len()];
        for placed in sol.layout_snapshot().placed_items().values() {
            let k = placed.item().idx();
            let i = *self.slots[k].get(cursor[k])?;
            cursor[k] += 1;
            let s = layout.shape(i);
            let (tx, ty) = placed.d_transf().translation();
            let (u, v) = placed.item().shape_orig().pre_transform.translation();
            // Rebuild the exact half-turn instead of using f32 sin(pi).
            let turn = placed.d_transf().rotation().cos() < 0.;
            let (dx, dy, angle) = if turn {
                (-f64::from(u) - s.w, -f64::from(v) - s.h, 180)
            } else {
                (f64::from(u), f64::from(v), 0)
            };
            p[i] = (
                f64::from(tx) + dx - BORDER,
                f64::from(ty) + dy - BORDER,
                angle,
            );
        }
        Some(p)
    }

    fn load(&self, layout: &Layout, poses: &[Pose], stretch: f64) -> Result<SPProblem> {
        let mut prob = SPProblem::new(self.instance.clone())?;
        prob.change_strip_width((layout.length(poses) * (1. + stretch) + 2. * BORDER) as f32)?;
        for (idx, slots) in self.slots.iter().enumerate() {
            let (u, v) = self
                .instance
                .item(idx)
                .shape_orig()
                .pre_transform
                .translation();
            for &i in slots {
                let (x, y, angle) = poses[i];
                let s = layout.shape(i);
                let x = x + (x + 0.5 * s.w) * stretch;
                let (dx, dy) = if angle == 180 {
                    (f64::from(u) + s.w, f64::from(v) + s.h)
                } else {
                    (-f64::from(u), -f64::from(v))
                };
                let dt = DTransformation::new(
                    (angle as f32).to_radians(),
                    ((x + dx + BORDER) as f32, (y + dy + BORDER) as f32),
                );
                prob.place_item(SPPlacement {
                    item_idx: idx,
                    d_transf: dt,
                });
            }
        }
        Ok(prob)
    }

    /// Sparrow left-bottom fill with a wall-clock check between placements.
    fn construct(&self, rng: &mut Xoshiro256PlusPlus, end: Instant) -> Result<Option<SPProblem>> {
        let mut prob = SPProblem::new(self.instance.clone())?;
        let mut order: Vec<_> = self
            .instance
            .items
            .iter()
            .map(|(item, n)| {
                let s = item.shape_cd();
                (
                    s.surrogate().convex_hull_area * s.diameter(),
                    item.idx(),
                    *n,
                )
            })
            .collect();
        order.sort_by(|a, b| b.0.total_cmp(&a.0));
        for (_, idx, n) in order {
            let item = self.instance.item(idx);
            for _ in 0..n {
                let mut tries = 0;
                loop {
                    if Instant::now() >= end || tries >= 24 {
                        return Ok(None);
                    }
                    let layout = prob.layout();
                    let eval = LBFEvaluator::new(layout, item);
                    let (sample, _) = search_placement(
                        layout,
                        item,
                        None,
                        eval,
                        sparrow::consts::LBF_SAMPLE_CONFIG,
                        rng,
                    );
                    if let Some((d_transf, SampleEval::Clear { .. })) = sample {
                        prob.place_item(SPPlacement {
                            item_idx: idx,
                            d_transf,
                        });
                        break;
                    }
                    tries += 1;
                    prob.change_strip_width(prob.strip_width() * 1.2)?;
                }
            }
        }
        prob.fit_strip()?;
        Ok(Some(prob))
    }
}

/// A feasible permutation of two x bands. Open a new seam through an
/// arrangement, move its left band behind the right one and optionally turn
/// a whole flexible band. Internal contacts survive the permutation. The
/// temporary marker can be longer than the incumbent.
pub(super) fn seam(layout: &Layout, p: &[Pose], rng: &mut Xoshiro256PlusPlus) -> Option<Vec<Pose>> {
    let n = p.len();
    if n < 2 {
        return None;
    }
    let mut order: Vec<_> = (0..n).collect();
    let center = |i: usize| p[i].0 + layout.shape(i).w * 0.5;
    order.sort_unstable_by(|&i, &j| center(i).total_cmp(&center(j)));
    let span = |idx: &[usize]| {
        let left = idx.iter().map(|&i| p[i].0).fold(f64::INFINITY, f64::min);
        let right = idx
            .iter()
            .map(|&i| p[i].0 + layout.shape(i).w)
            .fold(0., f64::max);
        (left, right)
    };
    // Prefer cuts that do not split two deeply interlocked bands.
    let guard = (n / 6).max(1);
    let k = (0..6)
        .map(|_| rng.random_range(guard..=n - guard))
        .min_by(|&a, &b| {
            let overlap = |k: usize| span(&order[..k]).1 - span(&order[k..]).0;
            overlap(a).total_cmp(&overlap(b))
        })?;
    let mut q = p.to_vec();
    let mut base = 0.;
    for band in [&order[k..], &order[..k]] {
        let (left, right) = span(band);
        let turn = rng.random_bool(0.5) && band.iter().all(|&i| layout.req.items[i].1 == -1);
        for &i in band {
            let (x, y, d) = p[i];
            let s = layout.shape(i);
            q[i] = if turn {
                (base + right - x - s.w, layout.req.width - y - s.h, 180 - d)
            } else {
                (base + x - left, y, d)
            };
        }
        base += right - left;
    }
    if !layout.normalize(&mut q) {
        return None;
    }
    if let Some(z) = layout.compact(&q)
        && layout.feasible(&z)
    {
        return Some(z);
    }
    layout.feasible(&q).then_some(q)
}

struct Stream<'c, 'a, 'b> {
    out: &'c mut Results<'a, 'b>,
    model: &'c Model,
    next_probe: Instant,
    repair: bool,
}

impl SolutionListener for Stream<'_, '_, '_> {
    fn report(&mut self, kind: ReportType, sol: &SPSolution) {
        // An unresolved f32 layout is also a source of orderings. A graph
        // repair on the exact contours can yield a legal f64 layout.
        if kind == ReportType::ExplImproving {
            if Instant::now() < self.next_probe
                || f64::from(sol.strip_width()) > 1.01 * self.out.length
            {
                return;
            }
            self.next_probe = Instant::now() + Duration::from_millis(100);
        }
        if let Some(mut p) = self.model.extract(self.out.layout, sol) {
            if self.repair
                && kind == ReportType::ExplInfeas
                && f64::from(sol.strip_width()) < 1.01 * self.out.length
                && self.out.layout.normalize(&mut p)
                && let Some(q) = super::polish::reopen(self.out.layout, &p, self.out.deadline, 0.)
            {
                self.out.consider(q);
            }
            self.out.consider(p);
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Start {
    Fresh,
    Continue,
    Incumbent,
    Seam,
}

pub fn improve(out: &mut Results<'_, '_>, warm: bool, lower_bound: f64) -> Result<()> {
    let layout = out.layout;
    let begin = Instant::now();
    let end = out.deadline;
    let trace = std::env::var_os("STRIP_REPORT").is_some();
    let mut polished = f64::INFINITY;
    let mut phase = if warm { Start::Incumbent } else { Start::Fresh };
    let reserve =
        Duration::from_secs_f64((layout.req.items.len() as f64 * 0.001).clamp(0.035, 0.4));
    if warm {
        // A short warm invocation should improve the exact marker before
        // paying to convert every contour to the f32 search representation.
        let until = begin + reserve.min(end.saturating_duration_since(begin).mul_f64(0.4));
        super::polish::polish(out, until, lower_bound, None);
        polished = out.length;
    }
    if out.failed || out.length <= lower_bound + 1e-9 || Instant::now() >= end {
        return Ok(());
    }
    // On an externally supplied incumbent, preserve unsimplified f32
    // geometry and reopen exact contacts before the first separation.
    // Cold construction keeps the cheaper conservative simplification.
    let repair = warm;
    let model = Model::new(layout, out.deadline, repair)?;
    let threads = layout.req.threads.clamp(1, 2);
    let mut rng = Xoshiro256PlusPlus::seed_from_u64(layout.req.seed);
    let mut expl = DEFAULT_SPARROW_CONFIG.expl_cfg;
    let mut cmpr = DEFAULT_SPARROW_CONFIG.cmpr_cfg;
    expl.max_conseq_failed_attempts = Some(5);
    for cfg in [&mut expl.separator_config, &mut cmpr.separator_config] {
        cfg.max_threads = threads;
        cfg.n_workers = threads;
        cfg.iter_no_imprv_limit = 72;
        cfg.strike_limit = 2;
    }
    // The exact f64 incumbent may have dozens of perfect contacts, which
    // collapse under f32 or conservative simplification. Keep a second
    // anchor that is directly reusable by Sparrow without any re-import.
    let mut anchor: Option<SPSolution> = None;
    let mut stale = 0usize;
    let mut stage = 0usize;
    if trace {
        eprintln!("import {:.4}", begin.elapsed().as_secs_f64());
    }
    while !out.failed && out.length > lower_bound + 1e-9 && Instant::now() < end {
        let before = out.length;
        let anchor_length = anchor
            .as_ref()
            .map(|s| s.strip_width())
            .unwrap_or(f32::INFINITY);
        let prob = match phase {
            Start::Fresh => {
                let Some(p) = model.construct(&mut rng, end)? else {
                    break;
                };
                p
            }
            Start::Continue => {
                let mut p = SPProblem::new(model.instance.clone())?;
                p.restore(anchor.as_ref().unwrap());
                p
            }
            Start::Incumbent => {
                let margin = (out.length * 4. * f64::from(f32::EPSILON)).max(0.002);
                if repair && let Some(q) = super::polish::reopen(layout, &out.best, end, margin) {
                    if trace {
                        eprintln!(
                            "reopen {:.5} {:.5} -> {:.5}",
                            begin.elapsed().as_secs_f64(),
                            out.length,
                            layout.length(&q)
                        );
                    }
                    out.publish(&q);
                    model.load(layout, &q, 0.)?
                } else {
                    model.load(layout, &out.best, 0.0008)?
                }
            }
            Start::Seam => {
                let Some(p) = seam(layout, &out.best, &mut rng) else {
                    phase = Start::Fresh;
                    continue;
                };
                out.consider(p.clone());
                if repair && let Some(q) = super::polish::reopen(layout, &p, end, 0.003) {
                    out.publish(&q);
                    model.load(layout, &q, 0.)?
                } else {
                    model.load(layout, &p, 0.0015)?
                }
            }
        };
        let mut sep = Separator::new(
            prob,
            Xoshiro256PlusPlus::seed_from_u64(rng.next_u64()),
            expl.separator_config,
        );
        if trace {
            eprintln!("init {:?} loss={}", phase, sep.ct.get_total_loss());
        }
        if sep.ct.get_total_loss() != 0. {
            let until =
                end.min(Instant::now() + Duration::from_millis(if stage == 0 { 280 } else { 950 }));
            let (sol, ct) = sep.separate(
                &BasicTerminator {
                    timeout: Some(until),
                },
                &mut DummySolListener,
            );
            if let Some(p) = model.extract(layout, &sol) {
                out.consider(p);
            }
            if ct.get_total_loss() != 0. {
                if trace {
                    eprintln!(
                        "skip {:.4} {:?} loss={:.4}",
                        begin.elapsed().as_secs_f64(),
                        phase,
                        ct.get_total_loss()
                    );
                }
                phase = if anchor.is_some() {
                    Start::Continue
                } else {
                    Start::Fresh
                };
                stale += 1;
                continue;
            }
        }
        // Early windows return a first LP-compressed answer quickly. Longer
        // windows let the guided search keep its history near a plateau.
        let slice = match stage {
            0 => 0.85,
            1 => 2.4,
            2 => 5.2,
            3 => 10.,
            _ => 22.,
        };
        let now = Instant::now();
        let available = end.saturating_duration_since(now);
        let leave = reserve.min(available.mul_f64(0.25));
        let stop = now + Duration::from_secs_f64(slice).min(available - leave);
        let split = now + stop.saturating_duration_since(now).mul_f64(0.83);
        expl.shrink_step = match phase {
            Start::Fresh => 0.0025,
            Start::Seam => 0.002,
            _ if stale % 3 == 1 => 0.00055,
            _ => 0.001,
        };
        let mut listener = Stream {
            model: &model,
            out,
            next_probe: Instant::now(),
            repair,
        };
        let solutions = exploration_phase(
            &mut sep,
            &mut listener,
            &BasicTerminator {
                timeout: Some(split),
            },
            &expl,
        );
        let mut best = solutions.into_iter().last().unwrap();
        cmpr.time_limit = stop.saturating_duration_since(Instant::now());
        if !cmpr.time_limit.is_zero() {
            best = compression_phase(
                &mut sep,
                &best,
                &mut listener,
                &BasicTerminator {
                    timeout: Some(stop),
                },
                &cmpr,
            );
        }
        let wall = best.strip_width();
        let pre_lp = out.length;
        let until = end.min(Instant::now() + reserve.mul_f64(1.5));
        if out.length < polished {
            super::polish::polish(out, until, lower_bound, None);
            polished = out.length;
        } else if f64::from(wall) < 1.02 * out.length
            && let Some(mut p) = model.extract(layout, &best)
            && layout.normalize(&mut p)
            && let Some(q) = layout.compact(&p)
            && layout.feasible(&q)
        {
            // A branch starts slightly behind but can overtake the incumbent.
            super::polish::polish(out, until, lower_bound, Some(q));
            polished = out.length;
        }
        if wall < anchor_length {
            anchor = Some(best);
        }
        if trace {
            eprintln!(
                "epoch {:.5} {:?} step={:.5} wall={wall:.4} exact={pre_lp:.5}->{:.5} evals={}",
                begin.elapsed().as_secs_f64(),
                phase,
                expl.shrink_step,
                out.length,
                sep.total_evals
            );
        }
        let changed = out.length + 1e-5 < before || wall + 0.05 < anchor_length;
        stale = if changed { 0 } else { stale + 1 };
        phase = if changed {
            Start::Continue
        } else {
            match stale % 6 {
                1 => Start::Seam,
                3 => Start::Fresh,
                5 => Start::Incumbent,
                _ => Start::Continue,
            }
        };
        stage += 1;
    }
    Ok(())
}
