//! Carry a close, collision-free but overlength construction into a
//! different search. Never publish a strip or restore its old tracker.
use super::*;

pub(crate) struct Approach {
    pub(super) n: usize,
    pub(super) width: f32,
    places: Vec<SPPlacement>,
}

impl Approach {
    pub(super) fn remember(slot: &mut Option<Self>, n: usize, earlier: &SPSolution, target: f32, range: f32) {
        let width = earlier.strip_width();
        if !(n > 0 && width > target && width <= target + range)
            || slot.as_ref().is_some_and(|x| x.n > n || (x.n == n && x.width <= width))
        {
            return;
        }
        let places = earlier
            .layout_snapshot()
            .placed_items()
            .values()
            .map(|p| SPPlacement { item_idx: p.item().idx(), d_transf: p.d_transf() })
            .collect();
        *slot = Some(Self { n, width, places });
    }

    pub(super) fn rebuild(&self, engine: &Engine<'_>, turned: bool, end: Instant) -> Option<SPProblem> {
        if self.n == 0
            || self.n > engine.n_cap
            || self.n.checked_mul(engine.set_items.len()) != Some(self.places.len())
            || self.width <= engine.target_width
            || !self.width.is_finite()
            || Instant::now() >= end
        {
            return None;
        }
        let mut counts = engine.row_counts(self.n);
        let mut p = SPProblem::new(engine.instance.clone()).ok()?;
        p.change_strip_width(self.width).ok()?;
        let b = p.layout().container().outer_cd().bbox();
        let (sx, sy) = (b.x_min + b.x_max, b.y_min + b.y_max);
        for place in &self.places {
            if Instant::now() >= end {
                return None;
            }
            let i = place.item_idx;
            let c = counts.get_mut(i)?;
            *c = c.checked_sub(1)?;
            let mut dt = place.d_transf;
            if turned {
                let (x, y) = dt.translation();
                let a = (dt.rotation() + std::f32::consts::PI).rem_euclid(std::f32::consts::TAU);
                dt = DTransformation::new(a, (sx - x, sy - y));
            }
            p.place_item(SPPlacement { item_idx: i, d_transf: dt });
        }
        (counts.iter().all(|&k| k == 0) && p.layout().is_collision_free()).then_some(p)
    }
}

impl Engine<'_> {
    pub(super) fn continue_strip(&mut self, attempt: Approach, end: Instant) -> Option<SPSolution> {
        let n = attempt.n;
        let turned = self.cfg.split_free;
        let p = attempt.rebuild(self, turned, end).or_else(|| attempt.rebuild(self, !turned, end))?;
        let gap = p.strip_width() - self.target_width;
        log::info!("[RESUME] n={n} over={gap:.2}");
        if crate::contact::BATCH_PROPOSALS && gap <= self.cfg.step_init * self.target_width
            && crate::BEST_N.load(std::sync::atomic::Ordering::SeqCst) > 0
            && self.fine.batch_compress(&p.save(), n, gap, end, self.cfg.seed) == Some(true)
        {
            return None;
        }
        if Instant::now() >= end {
            return None;
        }
        // An original-outline strip cannot be restored into the inflated
        // separator. Keep it separate and publish only a certified full fit.
        let now = Instant::now();
        let remaining = end.saturating_duration_since(now);
        if cfg!(feature = "train-gap-1mm") && self.cfg.rotation == crate::Rotation::Free
            && remaining.as_secs_f64() > 1.0 && self.fine.checkpoint.is_some()
        {
            let stop = now + remaining.mul_f64(0.24).min(std::time::Duration::from_secs(5));
            self.fine.contract_rigid(&p.save(), n, stop);
            if self.fine.saved(n) || Instant::now() >= end { return None; }
        }
        let mut sep = Separator::new(p, self.rng.clone(), self.sep_config());
        // Each active sweep advances the wall at most 16 mm. Leave room
        // for those stages and the last original-outline correction.
        // A failed local projection still returns to separator cuts.
        let now = Instant::now();
        let room = end.saturating_duration_since(now);
        let levels = (gap / 16.).ceil() as f64;
        let planned = std::time::Duration::from_secs_f64(self.cfg.sep_cap_min * (4. + levels));
        let mid = now + room.mul_f64(0.85).min(planned);
        if let Some(sol) =
            crate::contact::unlock_with_finish(&sep, self.target_width, mid, end, &mut self.fine)
        {
            return Some(sol);
        }
        if self.fine.saved(n) || Instant::now() >= end {
            return None;
        }
        self.cfg.step_init = self.cfg.step_min.max((0.25 * gap / self.target_width).min(self.cfg.step_init));
        self.cfg.splits = 1 + self.rng.random_range(0..3);
        self.compress_with_rebuild(&mut sep, end, None, Cut::Complete(n), false)
    }
}
