//! Continue on the complete sheet when a construction returns early.
//! A stalled separator or an unpromising row is local to a single attempt.
//! Only the absolute deadline and certified bounds end the outer search.
use super::*;
use crate::geom::Placed;
use crate::Writer;
use std::sync::atomic::Ordering;
use std::time::Duration;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Method {
    Free,
    Rows,
    Insert,
    Diagonal,
}

impl Method {
    fn at(round: usize) -> Self {
        [Self::Free, Self::Rows, Self::Insert, Self::Diagonal][round % 4]
    }

    fn window(self, cfg: &EngineConfig, pieces: usize) -> Duration {
        // Let expensive reconstructions run longer than a single
        // insertion. These limits never push back the global deadline.
        let setup = (pieces as f64 * 0.02).min(18.);
        let windows = match self {
            Self::Free => 10.,
            Self::Rows => 24.,
            Self::Insert => 8.,
            Self::Diagonal => 14.,
        };
        Duration::from_secs_f64((windows * cfg.sep_cap_min + setup).clamp(2., 75.))
    }
}

fn upper_bound(problem: &Problem) -> usize {
    let area = problem.area_upper_bound();
    crate::columns::rectangle_set_bound(problem)
        .and_then(|b| usize::try_from(b).ok())
        .map_or(area, |b| area.min(b))
}

fn plan(
    round: usize, saved: usize, upper: usize, now: Instant, deadline: Instant,
    seeds: &mut Xoshiro256PlusPlus,
) -> Option<(Method, u64)> {
    (saved < upper && now < deadline).then(|| (Method::at(round), seeds.random()))
}

pub(crate) fn continue_search(
    writer: &Writer, cfg: EngineConfig, deadline: Instant, mut close: Option<Approach>,
) -> Result<()> {
    let problem = writer.problem;
    let upper = upper_bound(problem);
    let mut seeds = Xoshiro256PlusPlus::seed_from_u64(cfg.seed);
    let mut round = 0;
    loop {
        let now = Instant::now();
        let current = crate::BEST_N.load(Ordering::SeqCst);
        let Some((method, seed)) = plan(round, current, upper, now, deadline, &mut seeds) else {
            info!("[SEARCH] done rounds={round} best={current} upper={upper}");
            return Ok(());
        };
        // Row and diagonal restarts build their own unrestricted angle catalogs.
        let method = match (cfg.rotation, method) {
            (crate::Rotation::Free, _) => method,
            (_, Method::Rows) => Method::Insert,
            (_, Method::Diagonal) => Method::Free,
            _ => method,
        };
        // The previous workers have joined. Only the most recent
        // successful atomic write may supply a starting layout.
        let warm = writer.lock.lock().unwrap().clone();
        let target = current + 1;
        let slice = method.window(&cfg, target.saturating_mul(problem.pieces_per_set()));
        let until = deadline.min(now + slice);
        let mut next = EngineConfig { seed, ..cfg };
        if method == Method::Free && (cfg.rot_rect || cfg.rot_step == 0.) {
            next.rot_rect = false;
            next.rot_step = 0.;
        }
        if method == Method::Insert {
            next.split_free = !cfg.split_free;
        }
        let emit = |pieces: &[Placed], n| writer.offer(pieces, n, "restart");
        let mut engine = match Engine::new(problem, next) {
            Ok(engine) => engine,
            Err(err) if method == Method::Free && cfg.rot_rect => {
                log::warn!("[SEARCH] free rotation unavailable: {err:#}");
                round += 1;
                continue;
            }
            Err(err) => return Err(err),
        };
        engine.fine.checkpoint = Some(&emit);
        info!("[SEARCH] round={round} method={method:?} target={target} left={:.2}",
            deadline.saturating_duration_since(now).as_secs_f64());
        // Give the best unfinished strip one new direction before
        // spending another window opening a completed layout. A strip
        // is consumed once. Only real length progress can re-enter it.
        let result = if (method == Method::Insert || round==0)
            && until.saturating_duration_since(Instant::now()).as_secs_f64() > cfg.sep_cap_min
            && close.as_ref().is_some_and(|a|a.n==target)
        {
            let previous=close.take().unwrap();
            let w=previous.width;
            let r=engine.continue_strip(previous,until);
            if engine.close.as_ref().is_some_and(|a|a.width + 0.2*cfg.step_min*engine.target_width>=w) {
                engine.close=None;
            }
            Ok(r)
        } else {
            engine.attempt(method, target, warm.as_deref(), until)
        };
        if let Some(a)=engine.close.take()
            && a.n==target && close.as_ref().is_none_or(|old|old.n!=target || old.width > a.width)
        {
            close=Some(a);
        }
        engine.fine.flush();
        match result {
            Ok(Some(sol)) => {
                let parts = crate::output::placed_from_solution(problem, engine.shift, &sol);
                emit(&parts, target);
            }
            Ok(None) => {}
            Err(err) => log::warn!("[SEARCH] {method:?} construction rejected: {err:#}"),
        }
        round += 1;
    }
}

impl Engine<'_> {
    fn attempt(
        &mut self, method: Method, n: usize, warm: Option<&[Placed]>, end: Instant,
    ) -> Result<Option<SPSolution>> {
        if Instant::now() >= end { return Ok(None); }
        if method == Method::Diagonal {
            if let Some(found) = self.diagonal_jump(n, end)? {
                return Ok(Some(found.sol));
            }
            if self.fine.saved(n) || Instant::now() >= end { return Ok(None); }
        }
        if method == Method::Rows || method == Method::Diagonal {
            // Change which pieces get first choice of the pockets
            // between the fixed rows without changing any quantities.
            self.set_items = varied_append_order(&self.set_items, &mut self.rng);
            if let Some(found) = self.rows_fill(n, end, true, n - 1)? {
                return Ok(Some(found.sol));
            }
            if !self.fine.saved(n) && Instant::now() < end
                && let Some(last) = self.blocked.take()
                && last.layout_snapshot().placed_items().len() == self.set_items.len() * n
            {
                let mut state = SPProblem::new(self.instance.clone())?;
                state.restore(&last);
                let sep = Separator::new(state, self.rng.clone(), self.sep_config());
                return Ok(crate::contact::unlock(&sep, self.target_width, end, &mut self.fine));
            }
            return Ok(None);
        }
        let now = Instant::now();
        let load_by = now + end.saturating_duration_since(now).mul_f64(0.25);
        let start = if let Some(placed) = warm {
            self.from_placed(placed, n - 1, load_by)?
        } else { None };
        let Some(best) = start else { return self.lbf_all(n, end); };
        if Instant::now() >= end { return Ok(None); }
        if method == Method::Insert {
            let gap = (self.set_fraction as f32 * self.rng.random_range(0.4..1.05)).min(0.25);
            if let Some(mut sep) = self.insert_set(&best, gap, end)? {
                return Ok(self.compress_with_rebuild(&mut sep, end, None, Cut::Complete(n), false));
            }
        }
        let order = varied_append_order(&self.set_items, &mut self.rng);
        let candidate = if method == Method::Free {
            self.choose_append(&best.sol, &order, end)?
        } else {
            self.choose_raster_append(&best.sol, &order, end)?
        };
        let Some(mut layout) = candidate else { return Ok(None); };
        if layout.strip_width() <= self.target_width {
            layout.change_strip_width(self.target_width)?;
            return Ok(Some(layout.save()));
        }
        let mut sep = Separator::new(layout, self.rng.clone(), self.sep_config());
        if method == Method::Free && Instant::now() < end
            && crate::contact::probe(&mut sep, self.target_width, end)
        {
            return Ok(Some(sep.prob.save()));
        }
        Ok(self.compress_with_rebuild(&mut sep, end, None, Cut::Complete(n), false))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::problem::PieceType;

    #[test]
    fn local_failures_change_method_and_stream_without_changing_the_goal() {
        let now = Instant::now();
        let end = now + Duration::from_secs(2);
        let mut seeds = Xoshiro256PlusPlus::seed_from_u64(17);
        let mut seen = std::collections::HashSet::new();
        for round in 0..12 {
            let (way, seed) = plan(round, 19, 20, now, end, &mut seeds).unwrap();
            assert_eq!(way, [Method::Free, Method::Rows, Method::Insert, Method::Diagonal][round % 4]);
            assert!(seen.insert(seed));
        }
        assert!(plan(1, 19, 20, end, end, &mut seeds).is_none());
        assert!(plan(1, 20, 20, now, end, &mut seeds).is_none());
    }

    #[test]
    fn rectangular_gap_proof_is_used_only_when_applicable() {
        let mut p = Problem {
            length: 90., width: 20., types: vec![PieceType {
                id: "test".into(), quantity: 1, area: 900.,
                shape: Shape::Polygon(vec![[0.,0.],[90.,0.],[90.,10.],[0.,10.]]),
            }],
        };
        assert_eq!(upper_bound(&p), if cfg!(feature = "train-gap-1mm") { 1 } else { 2 });
        p.types[0].shape = Shape::Circle(8.);
        p.types[0].area = 64. * std::f64::consts::PI;
        assert_eq!(upper_bound(&p), 8);
    }
}
