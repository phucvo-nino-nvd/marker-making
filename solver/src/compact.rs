//! Sequential-LP compaction of a feasible layout (translations only).
//!
//! Classic compaction (Li & Milenkovic, EJOR 84(3), 1995; Gomes & Oliveira, EJOR 171(3), 2006) moves all pieces at
//! once to the solution of a linear programme that minimises the used strip length while keeping every pair apart.
//! It complements sparrow's separator, which moves one piece at a time by sampling: the LP closes the slack that
//! sparrow leaves between pieces of a feasible layout (1–2 % of the length on our layouts) in a few deterministic steps.
//!
//! **Separation constraints.** We work on the engine's own collision shapes (simplified and already inflated by half
//! the cutting gap), so two shapes only need to stay `GAP` apart. For a vertex v of piece A and an edge [a, b] of
//! piece B, let c be the point of the edge closest to v, d = |v − c| and u = (v − c)/d. Because c is the closest point,
//! u·(v − s) ≥ d for every point s of the edge, and translations keep s − c fixed. Hence
//!
//! ```text
//!     u·(ΔA − ΔB) ≥ GAP − d        ⇒        dist(v', edge') ≥ GAP   for ANY translations ΔA, ΔB.
//! ```
//!
//! Each LP step bounds every move by a trust region |Δx|, |Δy| ≤ τ and constrains every vertex–edge pair (both ways)
//! that is closer than GAP + 3τ; farther pairs cannot come within GAP. The feasible set is convex and contains Δ = 0,
//! so every configuration on the segment 0 → Δ* also satisfies all constraints: no two shapes can pass through each
//! other or come within GAP. Every LP solution is therefore a valid layout (up to f32 rounding, which the engine
//! re-checks before the result is accepted). Repeating the step (sequential LP) converges to a locally shortest layout.

use jagua_rs::entities::PItemKey;
use jagua_rs::geometry::DTransformation;
use jagua_rs::probs::spp::entities::SPPlacement;
use microlp::{ComparisonOp, OptimizationDirection, Problem as Lp};
use sparrow::optimizer::separator::Separator;
use std::cmp::Ordering;
use std::time::{Duration, Instant};

/// Clearance kept between two collision shapes and between a shape and the container (mm). It absorbs the f32
/// rounding of the engine's coordinates (~1e-3 mm at x = 6000).
const GAP: f64 = 0.005;
/// Leftward pull on every piece (objective coefficient of each Δx), small against the strip length's coefficient 1.
const PULL: f64 = 1e-4;

#[derive(Debug, Clone, Copy)]
pub struct LpConfig {
    /// trust region per step and coordinate for each piece (mm)
    pub tau: f64,
    /// trust region of the relative move of two pieces whose convex hulls overlap (mm)
    pub tau_rel: f64,
    /// maximum LP steps per call
    pub max_iters: usize,
    /// stop when a step shortens the strip by less than this (mm)
    pub min_gain: f64,
    /// time budget per call
    pub max_secs: f64,
    /// only compact when the strip is within this fraction above the target width (f64::INFINITY = always)
    pub near: f64,
    pub solver: LpSolver,
    /// discard vertex–edge constraints implied by the relative trust region and other rows of the same pair
    pub prune: bool,
    /// compact after every feasible separation
    pub after_feasible: bool,
    /// compact the last feasible layout when the smallest shrink step fails
    pub when_stuck: bool,
}

impl Default for LpConfig {
    fn default() -> Self {
        LpConfig { tau: 20.0, tau_rel: 3.0, max_iters: 8, min_gain: 0.05, max_secs: 1.5, near: f64::INFINITY, solver: LpSolver::Clarabel, prune: false, after_feasible: true, when_stuck: false }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LpSolver {
    /// dual simplex (vertex solutions)
    Microlp,
    /// interior point
    Clarabel,
}

/// min c·x  s.t.  lo ≤ x ≤ hi,  Σ a_k x_k ≤ rhs for every row
struct Model {
    c: Vec<f64>,
    lo: Vec<f64>,
    hi: Vec<f64>,
    rows: Vec<(Vec<(usize, f64)>, f64)>,
}

fn solve_microlp(m: &Model, time: Duration) -> Option<Vec<f64>> {
    let mut lp = Lp::new(OptimizationDirection::Minimize);
    let vars: Vec<_> = (0..m.c.len()).map(|k| lp.add_var(m.c[k], (m.lo[k], m.hi[k]))).collect();
    for (terms, rhs) in &m.rows {
        lp.add_constraint(terms.iter().map(|&(k, a)| (vars[k], a)), ComparisonOp::Le, *rhs);
    }
    lp.set_time_limit(time);
    let out = lp.solve().map_err(|e| log::debug!("[LPC] microlp: {e}")).ok()?;
    let sol = out.solution()?;
    Some(vars.iter().map(|&v| sol[v]).collect())
}

fn solve_clarabel(m: &Model, time: Duration) -> Option<Vec<f64>> {
    use clarabel::algebra::CscMatrix;
    use clarabel::solver::{DefaultSettingsBuilder, DefaultSolver, IPSolver, NonnegativeConeT, SolverStatus};
    let nv = m.c.len();
    // bounds become rows too: x_k ≤ hi_k and −x_k ≤ −lo_k
    let (mut ii, mut jj, mut vv, mut b) = (vec![], vec![], vec![], vec![]);
    for (terms, rhs) in &m.rows {
        let r = b.len();
        for &(k, a) in terms {
            ii.push(r);
            jj.push(k);
            vv.push(a);
        }
        b.push(*rhs);
    }
    for k in 0..nv {
        if m.hi[k].is_finite() {
            ii.push(b.len());
            jj.push(k);
            vv.push(1.0);
            b.push(m.hi[k]);
        }
        if m.lo[k].is_finite() {
            ii.push(b.len());
            jj.push(k);
            vv.push(-1.0);
            b.push(-m.lo[k]);
        }
    }
    let nr = b.len();
    let a = CscMatrix::new_from_triplets(nr, nv, ii, jj, vv);
    let p = CscMatrix::<f64>::zeros((nv, nv));
    let settings = DefaultSettingsBuilder::default().verbose(false)
        .time_limit(time.as_secs_f64())
        // millimetre coordinates: a 1e-6 relative gap is far below the 0.005 mm safety margin
        .tol_gap_abs(1e-6)
        .tol_gap_rel(1e-6)
        .tol_feas(1e-7)
        .build()
        .ok()?;
    let mut solver = DefaultSolver::new(&p, &m.c, &a, &b, &[NonnegativeConeT(nr)], settings).ok()?;
    solver.solve();
    match solver.solution.status {
        SolverStatus::Solved | SolverStatus::AlmostSolved => Some(solver.solution.x.clone()),
        st => {
            log::debug!("[LPC] clarabel: {st:?}");
            None
        }
    }
}

#[derive(Debug, Clone, Copy)]
pub struct LpStats {
    pub w_before: f32,
    pub w_after: f32,
    pub iters: usize,
    pub rows: usize,
    pub secs: f64,
    /// time spent inside the LP solver
    pub solve_secs: f64,
}

struct Piece {
    pk: PItemKey,
    item_idx: usize,
    dt: DTransformation,
    pts: Vec<[f64; 2]>,
    hull: Vec<[f64; 2]>,
    shift: [f64; 2],
    bbox: [f64; 4],
}

fn bbox(pts: &[[f64; 2]]) -> [f64; 4] {
    let mut b = [f64::INFINITY, f64::INFINITY, f64::NEG_INFINITY, f64::NEG_INFINITY];
    for p in pts {
        b[0] = b[0].min(p[0]);
        b[1] = b[1].min(p[1]);
        b[2] = b[2].max(p[0]);
        b[3] = b[3].max(p[1]);
    }
    b
}

/// Closest point of segment [a, b] to p: (distance, unit vector from the closest point towards p).
fn closest(p: [f64; 2], a: [f64; 2], b: [f64; 2]) -> (f64, [f64; 2]) {
    let ab = [b[0] - a[0], b[1] - a[1]];
    let ap = [p[0] - a[0], p[1] - a[1]];
    let l2 = ab[0] * ab[0] + ab[1] * ab[1];
    let t = if l2 > 0.0 { ((ap[0] * ab[0] + ap[1] * ab[1]) / l2).clamp(0.0, 1.0) } else { 0.0 };
    let d = [p[0] - (a[0] + t * ab[0]), p[1] - (a[1] + t * ab[1])];
    let n = d[0].hypot(d[1]);
    if n > 0.0 { (n, [d[0] / n, d[1] / n]) } else { (0.0, [0.0, 0.0]) }
}

/// u·(Δa − Δb) ≥ rhs.
#[derive(Clone, Copy, Debug, PartialEq)]
struct SeparationRow {
    a: usize,
    b: usize,
    u: [f64; 2],
    rhs: f64,
}

impl SeparationRow {
    /// All normals refer to the same relative displacement d. Over |d_k| ≤ tau_rel,
    /// v·d ≥ s implies u·d ≥ s − tau_rel ||u − v||₁. The zero normal with s = 0 tests the box alone.
    fn implied_by(&self, v: [f64; 2], s: f64, tau_rel: f64) -> bool {
        if self.u == v {
            return self.rhs <= s;
        }
        let penalty = tau_rel * ((self.u[0] - v[0]).abs() + (self.u[1] - v[1]).abs());
        // Keep borderline rows if rounding in the bound or the comparison could decide the result.
        let guard = 32.0 * f64::EPSILON * (1.0 + s.abs() + self.rhs.abs() + penalty);
        s - self.rhs > penalty + guard
    }
}

/// All rows added since `start` belong to one interlocking pair. Keep a prefix of sufficient constraints.
fn prune_pair_rows(rows: &mut Vec<SeparationRow>, start: usize, first: usize, tau_rel: f64) {
    for row in &mut rows[start..] {
        if row.a != first {
            std::mem::swap(&mut row.a, &mut row.b);
            row.u = [-row.u[0], -row.u[1]];
        }
    }
    // A smaller rhs cannot dominate a larger rhs, so strong rows come first.
    rows[start..].sort_unstable_by(|left, right| right.rhs.total_cmp(&left.rhs));
    let mut end = start;
    for i in start..rows.len() {
        let row = rows[i];
        if row.implied_by([0.0, 0.0], 0.0, tau_rel)
            || rows[start..end].iter().any(|prior| row.implied_by(prior.u, prior.rhs, tau_rel))
        {
            continue;
        }
        rows[end] = row;
        end += 1;
    }
    rows.truncate(end);
}

/// Compacts the feasible layout held by `sep` towards x = 0. On success `sep` holds the compacted layout in a strip
/// narrowed to fit it (collision tracker rebuilt, loss 0) and the stats are returned. On failure (no gain, an LP
/// error, or a collision after rounding) `sep` is left as it was and `None` is returned.
pub fn compact(sep: &mut Separator, cfg: &LpConfig, deadline: Instant) -> Option<LpStats> {
    let t0 = Instant::now();
    let budget = deadline.min(t0 + Duration::from_secs_f64(cfg.max_secs));
    if sep.ct.get_total_loss() != 0.0 {
        return None;
    }
    let w0 = sep.prob.strip_width();
    let cb = sep.prob.layout().container().outer_cd().bbox();
    let (cx0, cy0, cy1) = (cb.x_min as f64 + GAP, cb.y_min as f64 + GAP, cb.y_max as f64 - GAP);
    let offset = w0 as f64 - cb.x_max as f64; // strip width minus the right edge of the usable region
    let mut pieces: Vec<Piece> = sep
        .prob
        .layout()
        .placed_items()
        .iter()
        .map(|(pk, pi)| {
            let pts: Vec<[f64; 2]> = pi.shape().vertices().iter().map(|p| [p.0 as f64, p.1 as f64]).collect();
            let bb = bbox(&pts);
            let hull = crate::problem::convex_hull(&pts);
            Piece { pk, item_idx: pi.item().idx(), dt: pi.d_transf(), pts, hull, shift: [0.0, 0.0], bbox: bb }
        })
        .collect();
    let n = pieces.len();
    if n == 0 {
        return None;
    }
    let init_pts: Vec<Vec<[f64; 2]>> = pieces.iter().map(|p| p.pts.clone()).collect();
    let l_start = pieces.iter().map(|p| p.bbox[2]).fold(f64::NEG_INFINITY, f64::max);
    let mut l_cur = l_start;
    let mut iters = 0;
    let mut rows_last = 0;
    let tau = cfg.tau;
    // pairs farther apart than `margin` cannot meet when each piece moves at most tau per coordinate
    let margin = GAP + 3.0 * tau;
    // inside an interlocking pair the relative move is at most tau_rel per coordinate, so at most √2·tau_rel in
    // length: vertex–edge pairs farther apart than GAP + 1.5·tau_rel cannot come within GAP
    let tau_rel = cfg.tau_rel.min(tau);
    let margin_rel = GAP + 1.5 * tau_rel;
    let mut relaxed = false;
    let mut solve_secs = 0.0;

    while iters < cfg.max_iters && Instant::now() < budget {
        // candidate pairs: bounding boxes within `margin` (sweep over x)
        let mut order: Vec<usize> = (0..n).collect();
        order.sort_by(|&a, &b| pieces[a].bbox[0].total_cmp(&pieces[b].bbox[0]));
        let mut frozen = vec![false; n];
        let mut rows: Vec<SeparationRow> = vec![];
        let mut linked: Vec<(usize, usize)> = vec![]; // |ΔA − ΔB| ≤ tau_rel per coordinate
        for (k, &i) in order.iter().enumerate() {
            let bi = pieces[i].bbox;
            for &j in &order[k + 1..] {
                let bj = pieces[j].bbox;
                if bj[0] > bi[2] + margin {
                    break;
                }
                if bj[1] > bi[3] + margin || bi[1] > bj[3] + margin {
                    continue;
                }
                // convex hulls apart: one separating-hyperplane row is exact and enough (u·(a − b) ≥ d for all
                // points of the two hulls, so u·(ΔA − ΔB) ≥ GAP − d keeps them GAP apart under any translation)
                if let Some((d, u)) = hull_clearance(&pieces[i].hull, &pieces[j].hull) {
                    if d >= margin {
                        continue;
                    }
                    if d >= 1e-6 {
                        rows.push(SeparationRow { a: i, b: j, u, rhs: if relaxed { (GAP - d).min(0.0) } else { GAP - d } });
                        continue;
                    }
                }
                // interlocking pair: bound its relative move, constrain every vertex–edge pair that could meet
                if bj[0] > bi[2] + margin_rel || bi[0] > bj[2] + margin_rel || bj[1] > bi[3] + margin_rel || bi[1] > bj[3] + margin_rel {
                    // boxes this far apart cannot meet under the relative bound either
                    linked.push((i, j));
                    continue;
                }
                linked.push((i, j));
                let start = rows.len();
                for (a, b) in [(i, j), (j, i)] {
                    let (pa, pb) = (&pieces[a].pts, &pieces[b].pts);
                    let nb = pb.len();
                    for &v in pa {
                        for e in 0..nb {
                            let (d, u) = closest(v, pb[e], pb[(e + 1) % nb]);
                            if d >= margin_rel {
                                continue;
                            }
                            if d < 1e-6 {
                                // touching (f32 rounding): no direction to keep, so neither piece moves this step
                                frozen[a] = true;
                                frozen[b] = true;
                                continue;
                            }
                            // pairs closer than GAP (f32 rounding of the engine's own layout) are pushed out to GAP,
                            // so that re-placing the pieces in f32 cannot make them collide; relaxed: just not closer
                            rows.push(SeparationRow { a, b, u, rhs: if relaxed { (GAP - d).min(0.0) } else { GAP - d } });
                        }
                    }
                }
                if cfg.prune {
                    prune_pair_rows(&mut rows, start, i, tau_rel);
                }
            }
        }
        // variables: Δx_i = 2i, Δy_i = 2i + 1, L = 2n
        let mut model = Model { c: vec![0.0; 2 * n + 1], lo: vec![0.0; 2 * n + 1], hi: vec![0.0; 2 * n + 1], rows: vec![] };
        for i in 0..n {
            let b = pieces[i].bbox;
            model.c[2 * i] = PULL;
            if !frozen[i] {
                // keep 0 feasible even if f32 rounding put a shape marginally outside the region
                model.lo[2 * i] = (-tau).max(cx0 - b[0]).min(0.0);
                model.hi[2 * i] = tau;
                model.lo[2 * i + 1] = (-tau).max(cy0 - b[1]).min(0.0);
                model.hi[2 * i + 1] = tau.min(cy1 - b[3]).max(0.0);
            }
            // x_max_i + Δx_i ≤ L
            model.rows.push((vec![(2 * i, 1.0), (2 * n, -1.0)], -b[2]));
        }
        model.c[2 * n] = 1.0;
        model.lo[2 * n] = cx0;
        model.hi[2 * n] = f64::INFINITY;
        for &SeparationRow { a, b, u, rhs } in &rows {
            // u·(ΔA − ΔB) ≥ rhs  ⇔  −u·ΔA + u·ΔB ≤ −rhs
            model.rows.push((vec![(2 * a, -u[0]), (2 * a + 1, -u[1]), (2 * b, u[0]), (2 * b + 1, u[1])], -rhs));
        }
        for &(a, b) in &linked {
            for k in 0..2 {
                model.rows.push((vec![(2 * a + k, 1.0), (2 * b + k, -1.0)], tau_rel));
                model.rows.push((vec![(2 * a + k, -1.0), (2 * b + k, 1.0)], tau_rel));
            }
        }
        rows_last = rows.len() + 4 * linked.len();
        let left = budget.saturating_duration_since(Instant::now());
        if left.is_zero() {
            break;
        }
        let t_solve = Instant::now();
        let solved = match cfg.solver {
            LpSolver::Microlp => solve_microlp(&model, left),
            LpSolver::Clarabel => solve_clarabel(&model, left),
        };
        solve_secs += t_solve.elapsed().as_secs_f64();
        let Some(x) = solved else {
            // infeasible when a too-close pair cannot be pushed out to GAP: retry keeping such pairs as they are
            if !relaxed {
                relaxed = true;
                continue;
            }
            break;
        };
        let mut l_new = f64::NEG_INFINITY;
        for (i, p) in pieces.iter_mut().enumerate() {
            let (dx, dy) = (x[2 * i], x[2 * i + 1]);
            for q in p.pts.iter_mut().chain(p.hull.iter_mut()) {
                q[0] += dx;
                q[1] += dy;
            }
            p.shift[0] += dx;
            p.shift[1] += dy;
            p.bbox = bbox(&p.pts);
            l_new = l_new.max(p.bbox[2]);
        }
        iters += 1;
        let gain = l_cur - l_new;
        l_cur = l_new;
        if gain < cfg.min_gain {
            break;
        }
    }

    if l_start - l_cur < cfg.min_gain {
        return None;
    }
    let saved = sep.prob.save();
    let mut new_keys = Vec::with_capacity(n);
    for p in &pieces {
        if p.shift == [0.0, 0.0] {
            new_keys.push(p.pk);
            continue;
        }
        let (tx, ty) = p.dt.translation();
        let new = DTransformation::new(p.dt.rotation(), ((tx as f64 + p.shift[0]) as f32, (ty as f64 + p.shift[1]) as f32));
        sep.prob.remove_item(p.pk);
        new_keys.push(sep.prob.place_item(SPPlacement { item_idx: p.item_idx, d_transf: new }));
    }
    let w_new = ((l_cur + offset + 0.01) as f32).min(w0);
    if sep.change_strip_width(w_new, Some(f32::MAX)).is_err() || sep.ct.get_total_loss() != 0.0 {
        {
// diagnostics: which pairs collide, and their distance in the model before and after
            let dist = |a: &[[f64; 2]], b: &[[f64; 2]]| {
                let mut d = f64::INFINITY;
                for (p, q) in [(a, b), (b, a)] {
                    for &v in p {
                        for e in 0..q.len() {
                            d = d.min(closest(v, q[e], q[(e + 1) % q.len()]).0);
                        }
                    }
                }
                d
            };
            let cont = new_keys.iter().filter(|&&k| sep.ct.get_container_loss(k) > 0.0).count();
            for a in 0..n {
                for b in a + 1..n {
                    if sep.ct.get_pair_loss(new_keys[a], new_keys[b]) > 0.0 {
                        log::info!(
                            "[LPC] collision {a}-{b}: model distance {:.5} -> {:.5}, shifts ({:.3},{:.3}) ({:.3},{:.3}), vertices {} {}",
                            dist(&init_pts[a], &init_pts[b]),
                            dist(&pieces[a].pts, &pieces[b].pts),
                            pieces[a].shift[0], pieces[a].shift[1], pieces[b].shift[0], pieces[b].shift[1],
                            pieces[a].pts.len(), pieces[b].pts.len()
                        );
                    }
                }
            }
            log::info!("[LPC] compacted layout collides after rounding ({cont} container collisions), reverted");
        }
        let _ = sep.change_strip_width(w0, Some(f32::MAX));
        sep.rollback(&saved, None);
        return None;
    }
    Some(LpStats { w_before: w0, w_after: w_new, iters, rows: rows_last, secs: t0.elapsed().as_secs_f64(), solve_secs })
}

/// Positive clearance and a unit normal pointing from B towards A. Both hulls are CCW.
/// The nearest point to the origin on A + (-B) gives the Euclidean separation.
fn hull_clearance(a: &[[f64; 2]], b: &[[f64; 2]]) -> Option<(f64, [f64; 2])> {
    // A degenerate hull goes through the regular vertex-edge constraints in the caller.
    if a.len() < 3 || b.len() < 3 {
        return None;
    }
    let by_yx = |p: &[f64; 2], q: &[f64; 2]| {
        if p[1] == q[1] { p[0].total_cmp(&q[0]) } else { p[1].total_cmp(&q[1]) }
    };
    let mut ai = (0..a.len()).min_by(|&i, &j| by_yx(&a[i], &a[j])).unwrap();
    let mut bi = (0..b.len()).max_by(|&i, &j| by_yx(&b[i], &b[j])).unwrap();
    let (mut left_a, mut left_b) = (a.len(), b.len());
    let mut p = subtract(a[ai], b[bi]);
    let mut nearest = p;
    let mut best_sq = dot2(p, p);
    let mut outside = false;

    // The edge directions in each boundary are already in polar order from its lowest vertex.
    while left_a > 0 || left_b > 0 {
        let an = if ai + 1 == a.len() { 0 } else { ai + 1 };
        let bn = if bi + 1 == b.len() { 0 } else { bi + 1 };
        let order = if left_a == 0 {
            Ordering::Greater
        } else if left_b == 0 {
            Ordering::Less
        } else {
            polar_order(subtract(a[an], a[ai]), subtract(b[bi], b[bn]))
        };
        if order != Ordering::Greater {
            ai = an;
            left_a -= 1;
        }
        if order != Ordering::Less {
            bi = bn;
            left_b -= 1;
        }
        let q = subtract(a[ai], b[bi]);
        let edge = subtract(q, p);
        outside |= p[0] * q[1] - p[1] * q[0] < 0.0;
        let length_sq = dot2(edge, edge);
        if length_sq > 0.0 {
            let t = (-dot2(p, edge) / length_sq).clamp(0.0, 1.0);
            let point = [p[0] + t * edge[0], p[1] + t * edge[1]];
            let d_sq = dot2(point, point);
            if d_sq < best_sq {
                best_sq = d_sq;
                nearest = point;
            }
        }
        p = q;
    }
    if !outside || best_sq == 0.0 {
        return None;
    }
    let d = best_sq.sqrt();
    let u = [nearest[0] / d, nearest[1] / d];
    // Re-evaluate the supporting gap along u, especially for nearly touching hulls where
    // normalising a small residual magnifies rounding. A positive projection certifies separation.
    let origin = b[0];
    let project = |&v: &[f64; 2]| dot2(subtract(v, origin), u);
    let gap = a.iter().map(project).fold(f64::INFINITY, f64::min)
        - b.iter().map(project).fold(f64::NEG_INFINITY, f64::max);
    (gap > 0.0).then_some((gap.min(d), u))
}

fn subtract(a: [f64; 2], b: [f64; 2]) -> [f64; 2] {
    [a[0] - b[0], a[1] - b[1]]
}

fn dot2(a: [f64; 2], b: [f64; 2]) -> f64 {
    a[0] * b[0] + a[1] * b[1]
}

fn polar_order(a: [f64; 2], b: [f64; 2]) -> Ordering {
    let lower = |v: [f64; 2]| v[1] < 0.0 || (v[1] == 0.0 && v[0] < 0.0);
    lower(a).cmp(&lower(b)).then_with(|| {
        let cross = a[0] * b[1] - a[1] * b[0];
        if cross > 0.0 { Ordering::Less } else if cross < 0.0 { Ordering::Greater } else { Ordering::Equal }
    })
}

#[cfg(test)]
mod tests {
    use super::{SeparationRow, dot2, hull_clearance, prune_pair_rows, subtract};
    use crate::problem::convex_hull;

    #[test]
    fn prune_compares_both_directions_in_the_same_frame() {
        let previous_pair = SeparationRow { a: 8, b: 9, u: [1.0, 0.0], rhs: 3.0 };
        let lower = SeparationRow { a: 2, b: 1, u: [1.0, 0.0], rhs: -0.1 };
        let upper = SeparationRow { a: 1, b: 2, u: [1.0, 0.0], rhs: -0.2 };
        let reversed_duplicate = SeparationRow { a: 1, b: 2, u: [-1.0, 0.0], rhs: lower.rhs };
        let box_only = SeparationRow { u: [0.0, 1.0], rhs: -3.2, ..lower };
        let mut rows = vec![previous_pair, upper, box_only, reversed_duplicate, lower];
        prune_pair_rows(&mut rows, 1, 2, 3.0);
        assert_eq!(rows, [previous_pair, lower, SeparationRow { u: [-1.0, 0.0], rhs: upper.rhs, ..lower }]);
    }

    #[test]
    fn prune_preserves_nearly_parallel_constraints_when_the_bound_is_tight() {
        let base = SeparationRow { a: 0, b: 1, u: [1.0, 0.0], rhs: 0.0 };
        let angle = 0.01_f64;
        let u = [angle.cos(), angle.sin()];
        // (0, −3) obeys base, but violates a nearly parallel row when rhs = −0.02.
        let independent = SeparationRow { u, rhs: -0.02, ..base };
        let redundant = SeparationRow { u, rhs: -0.04, ..base };
        assert!(!independent.implied_by(base.u, base.rhs, 3.0));
        assert!(redundant.implied_by(base.u, base.rhs, 3.0));
        let bound = 3.0 * ((1.0 - u[0]) + u[1]);
        let borderline = SeparationRow { u, rhs: -bound, ..base };
        assert!(!borderline.implied_by(base.u, base.rhs, 3.0));
    }

    #[test]
    fn parallel_edges_and_diagonal_gaps() {
        let a = [[0.0, 0.0], [2.0, -0.0], [2.0, 2.0], [0.0, 2.0]];
        for (dx, dy, expected) in [(0.0, 0.0, 0.0), (2.0, 1.0, 0.0), (3.0, 0.0, 1.0), (5.0, 6.0, 5.0)] {
            let b = a.map(|[x, y]| [x + dx, y + dy]);
            for (left, right) in [(&a, &b), (&b, &a)] {
                let result = hull_clearance(left, right);
                assert_eq!(result.is_none(), expected == 0.0);
                assert!((result.map_or(0.0, |r| r.0) - expected).abs() < 1e-12);
            }
        }
    }

    #[test]
    fn linear_sweep_matches_the_hull_of_all_vertex_differences() {
        let a = [[0.0, 0.0], [5.0, 0.0], [4.0, 2.0], [2.0, 3.0], [-1.0, 1.0]];
        for turn in 0..64 {
            let (sin, cos) = (f64::from(turn) * 0.11).sin_cos();
            for shift in [1.25, 4.0, 7.5] {
                let b = a.map(|[x, y]| [cos*x - sin*y + shift, sin*x + cos*y - 1.7]);
                let points: Vec<_> = a.iter().flat_map(|&p| b.iter().map(move |&q| subtract(p, q))).collect();
                let difference = convex_hull(&points);
                let edges = difference.iter().zip(difference.iter().cycle().skip(1));
                let disjoint = edges.clone().any(|(p, q)| p[0]*q[1] - p[1]*q[0] < 0.0);
                let result = hull_clearance(&a, &b);
                assert_eq!(result.is_some(), disjoint);
                if let Some((gap, normal)) = result {
                    let exact = edges.map(|(&p, &q)| super::closest([0.0, 0.0], p, q).0).fold(f64::INFINITY, f64::min);
                    assert!((gap - exact).abs() < 1e-10);
                    assert!(points.iter().all(|&v| dot2(v, normal) >= gap - 1e-12));
                }
            }
        }
    }
}
