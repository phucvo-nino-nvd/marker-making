//! Translation-only local search on the original contours, with the wall
//! moving as part of the LP. The geometry is fixed by the input angles.
//! Unlike a full disjunctive MIP, each solve fixes a separating direction
//! between each pair of nearby contour segments. A new LP can choose new sides.
use super::{Layout, Point, Pose, Results};
use clarabel::algebra::CscMatrix;
use clarabel::solver::{
    DefaultSettingsBuilder, DefaultSolver, IPSolver, NonnegativeConeT, SolverStatus,
};
use std::time::Instant;

// A delta moves the first object relative to the second. Feasible motions
// satisfy n dot delta <= gap. Normals are unit length and point outwards.
#[derive(Clone, Copy, Debug)]
struct Plane {
    n: Point,
    gap: f64,
}

impl Plane {
    #[inline]
    fn slack(&self, p: Point) -> f64 {
        self.gap - self.n[0] * p[0] - self.n[1] * p[1]
    }
    #[inline]
    fn span(&self, r: Point) -> f64 {
        self.n[0].abs() * r[0] + self.n[1].abs() * r[1]
    }
}

// A closed edge of a CCW polygon. The displacement vectors making it
// intersect another edge form a parallelogram. Its face normals come from
// the two edges. Bounding-box axes also handle disjoint collinear segments.
pub(super) struct Cell {
    a: Point,
    b: Point,
    n: Point,
    y: Point,
    min_x: f64,
    max_x: f64,
}
impl Cell {
    pub(super) fn edges(s: &super::outline::Shape, turn: bool) -> Vec<Self> {
        let rotate = |[x, y]: Point| if turn { [s.w - x, s.h - y] } else { [x, y] };
        let mut v = Vec::new();
        for (&a, &b) in s.points.iter().zip(s.points.iter().cycle().skip(1)) {
            let (a, b) = (rotate(a), rotate(b));
            let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
            let norm = dx.hypot(dy);
            if norm == 0. {
                continue;
            }
            v.push(Self {
                a,
                b,
                n: [dy / norm, -dx / norm],
                y: [a[1].min(b[1]), a[1].max(b[1])],
                min_x: a[0].min(b[0]),
                max_x: a[0].max(b[0]),
            });
        }
        v.sort_unstable_by(|a, b| a.y[0].total_cmp(&b.y[0]));
        v
    }
    #[inline]
    fn projections(&self, b: &Self, [dx, dy]: Point) -> [f64; 2] {
        let [u, v] = self.n;
        let project = |[x, y]: Point| u * (dx + x - self.a[0]) + v * (dy + y - self.a[1]);
        [project(b.a), project(b.b)]
    }
    #[inline]
    fn separator(&self, b: &Self, [dx, dy]: Point, r: Point, toward: Point) -> Option<Plane> {
        let [a1, a2] = self.projections(b, [dx, dy]);
        let [b1, b2] = b.projections(self, [-dx, -dy]);
        let (na, nb) = (self.n, b.n);
        let mut best = Plane {
            n: na,
            gap: a1.min(a2),
        };
        let mut span = best.span(r);
        if best.gap >= span {
            return None;
        }
        let sides = [
            Plane {
                n: [-nb[0], -nb[1]],
                gap: b1.min(b2),
            },
            Plane {
                n: [-na[0], -na[1]],
                gap: -a1.max(a2),
            },
            Plane {
                n: nb,
                gap: -b1.max(b2),
            },
            Plane {
                n: [1., 0.],
                gap: b.min_x + dx - self.max_x,
            },
            Plane {
                n: [-1., 0.],
                gap: self.min_x - dx - b.max_x,
            },
            Plane {
                n: [0., 1.],
                gap: b.y[0] + dy - self.y[1],
            },
            Plane {
                n: [0., -1.],
                gap: self.y[0] - dy - b.y[1],
            },
        ];
        for side in sides {
            let w = side.span(r);
            if side.gap >= w {
                return None;
            }
            // At a shared vertex several axes have zero slack. Prefer one
            // consistent with the separation of the two piece centres.
            // Otherwise the two ends of a flat seam can choose opposite
            // normals and prevent an otherwise possible small opening.
            let tie = toward != [0., 0.] && side.gap.abs() < 1e-6 && best.gap.abs() < 1e-6;
            let ahead = (side.n[0] - best.n[0]) * toward[0] + (side.n[1] - best.n[1]) * toward[1];
            if (tie && ahead > 1e-9) || (!tie && side.gap * span > best.gap * w + 1e-11) {
                best = side;
                span = w;
            }
        }
        Some(best)
    }
}
// All inequalities for a pair live in the same two-dimensional displacement
// space. Clip its trust rectangle before building the large sparse LP. Keep
// only planes touching the final polygon. This also supports exact slides.
#[derive(Default)]
struct Window {
    planes: Vec<Plane>,
    kept: Vec<Plane>,
    polygon: Vec<Point>,
    scratch: Vec<Point>,
}
impl Window {
    fn prune(&mut self, [x, y]: Point, signed: bool) -> Option<()> {
        self.polygon.clear();
        self.polygon.extend([[-x, -y], [x, -y], [x, y], [-x, y]]);
        self.planes.sort_unstable_by(|a, b| a.gap.total_cmp(&b.gap));
        self.kept.clear();
        for mut plane in self.planes.drain(..) {
            // The f64 certificate allows a numerical residue at contacts.
            if !signed {
                plane.gap = plane.gap.max(0.);
            }
            if self.polygon.iter().all(|&p| plane.slack(p) >= -1e-10) {
                continue;
            }
            self.scratch.clear();
            let mut prev = *self.polygon.last().unwrap();
            let mut a = plane.slack(prev);
            for &p in &self.polygon {
                let b = plane.slack(p);
                if (a < 0.) != (b < 0.) {
                    let t = a / (a - b);
                    self.scratch.push([
                        prev[0] + t * (p[0] - prev[0]),
                        prev[1] + t * (p[1] - prev[1]),
                    ]);
                }
                if b >= 0. {
                    self.scratch.push(p);
                }
                prev = p;
                a = b;
            }
            // A penetration repair can leave no feasible motion. For a
            // certified start preserve the origin on numerical collapse.
            if self.scratch.is_empty() {
                if signed {
                    return None;
                }
                self.scratch.push([0., 0.]);
            }
            std::mem::swap(&mut self.polygon, &mut self.scratch);
            self.kept.push(plane);
        }
        self.kept
            .retain(|p| self.polygon.iter().any(|&v| p.slack(v) <= 1e-8));
        Some(())
    }

    fn for_pair(
        &mut self,
        a: &[Cell],
        b: &[Cell],
        [dx, dy]: Point,
        r: Point,
        signed: bool,
        toward: Point,
    ) -> Option<&[Plane]> {
        self.planes.clear();
        let mut first = 0;
        for aa in a {
            while first < b.len() && b[first].y[1] + dy + r[1] <= aa.y[0] {
                first += 1;
            }
            for bb in &b[first..] {
                if bb.y[0] + dy >= aa.y[1] + r[1] {
                    break;
                }
                if bb.min_x + dx >= aa.max_x + r[0] || bb.max_x + dx + r[0] <= aa.min_x {
                    continue;
                }
                if let Some(normal) = aa.separator(bb, [dx, dy], r, toward) {
                    self.planes.push(normal);
                }
            }
        }
        self.prune(r, signed)?;
        Some(&self.kept)
    }
}

#[derive(Default)]
struct Rows {
    i: Vec<usize>,
    j: Vec<usize>,
    v: Vec<f64>,
    b: Vec<f64>,
}
impl Rows {
    fn le<const N: usize>(&mut self, terms: [(usize, f64); N], rhs: f64) {
        for (idx, v) in terms {
            if v != 0. {
                self.i.push(self.b.len());
                self.j.push(idx);
                self.v.push(v);
            }
        }
        self.b.push(rhs);
    }

    fn solve(self, end: Instant, wall: usize, soft: usize) -> Option<Vec<f64>> {
        let n = wall + 1 + soft;
        let m = self.b.len();
        let a = CscMatrix::new_from_triplets(m, n, self.i, self.j, self.v);
        let h = CscMatrix::<f64>::zeros((n, n));
        let mut c = vec![0.; n];
        c[wall] = if soft > 0 { -1e-5 } else { -1. };
        c[wall + 1..].fill(-1.);
        let remaining = end.saturating_duration_since(Instant::now()).as_secs_f64();
        if remaining < 0.0005 {
            return None;
        }
        let settings = DefaultSettingsBuilder::default()
            .verbose(false)
            .max_threads(1)
            .max_iter(40)
            .time_limit(remaining)
            .tol_gap_abs(1e-10)
            .tol_gap_rel(1e-10)
            .tol_feas(1e-10)
            .build()
            .ok()?;
        let mut solver =
            DefaultSolver::new(&h, &c, &a, &self.b, &[NonnegativeConeT(m)], settings).ok()?;
        solver.solve();
        match solver.solution.status {
            SolverStatus::Solved | SolverStatus::AlmostSolved => Some(solver.solution.x),
            _ => None,
        }
    }
}

// Scale all local motions by a common radius. A uniform affine contraction
// of the strip is factored out, so a long marker can shrink by several radii
// without over-constraining interactions between adjacent pieces.
fn trial(
    layout: &Layout,
    p: &[Pose],
    cells: &[[Vec<Cell>; 2]],
    tau: f64,
    limit: f64,
    repair: Option<f64>,
    end: Instant,
) -> Option<Vec<Pose>> {
    let n = p.len();
    let wall = 2 * n;
    let l = layout.length(p);
    let mut rows = Rows::default();
    let mut window = Window::default();
    let mut soft = 0usize;
    let margin = repair.unwrap_or(0.);
    // None fixes nonnegative shrink for ordinary compaction. Zero asks
    // for a signed penetration repair. Positive precision asks for a
    // temporary opening of numerical contacts for f32 re-import.
    let signed = repair == Some(0.);
    let alpha: Vec<_> = p
        .iter()
        .enumerate()
        .map(|(i, &(x, _, _))| (x + layout.shape(i).w * 0.5) / l)
        .collect();

    rows.le(
        [(wall, -1.)],
        if repair.is_some() { limit / tau } else { 0. },
    );
    rows.le([(wall, 1.)], limit / tau);
    for (i, &(x, y, d)) in p.iter().enumerate() {
        if Instant::now() >= end {
            return None;
        }
        let a = layout.shape(i);
        let u = 2 * i;
        let v = u + 1;
        rows.le([(u, -1.)], 1.);
        rows.le([(u, 1.)], 1.);
        rows.le([(u, -1.), (wall, alpha[i])], x / tau);
        rows.le(
            [(u, 1.), (wall, 1. - alpha[i])],
            (l - x - a.w).max(0.) / tau,
        );
        rows.le([(v, -1.)], (y / tau).min(1.));
        rows.le(
            [(v, 1.)],
            ((layout.req.width - y - a.h).max(0.) / tau).min(1.),
        );
        for (j, &(z, t, r)) in p[..i].iter().enumerate() {
            let b = layout.shape(j);
            let da = alpha[j] - alpha[i];
            let reach = 2. * tau + margin;
            let range = [reach + da.abs() * limit, reach];
            if z >= x + a.w + range[0]
                || x >= z + b.w + range[0]
                || t >= y + a.h + range[1]
                || y >= t + b.h + range[1]
            {
                continue;
            }
            let first = &cells[layout.req.items[i].0][(d == 180) as usize];
            let second = &cells[layout.req.items[j].0][(r == 180) as usize];
            let toward = if margin > 0. {
                [z - x + 0.5 * (b.w - a.w), t - y + 0.5 * (b.h - a.h)]
            } else {
                [0., 0.]
            };
            let planes = window.for_pair(first, second, [z - x, t - y], range, signed, toward)?;
            // A saturated row of panels may forbid positive clearance
            // everywhere at once. Maximise the sum of independently capped
            // openings on possible contacts, allowing tight ones to stay put.
            let contact = margin > 0. && !planes.is_empty();
            let variable = if contact {
                soft += 1;
                let idx = wall + soft;
                rows.le([(idx, -1.)], 0.);
                rows.le([(idx, 1.)], margin / tau);
                (idx, 1.)
            } else {
                (0, 0.)
            };
            for plane in planes {
                let [nx, ny] = plane.n;
                rows.le(
                    [
                        (u, nx),
                        (v, ny),
                        (2 * j, -nx),
                        (2 * j + 1, -ny),
                        (wall, da * nx),
                        variable,
                    ],
                    plane.gap / tau,
                );
            }
        }
    }
    let delta = rows.solve(end, wall, soft)?;
    if soft > 0 && std::env::var_os("STRIP_REPORT").is_some() {
        let open = delta[wall + 1..]
            .iter()
            .filter(|&&d| d * tau > margin * 0.8)
            .count();
        eprintln!("clearance {open}/{soft} dx={:.6}", delta[wall] * tau);
    }
    if (repair.is_none() && delta[wall] <= 1e-9) || delta.iter().any(|x| !x.is_finite()) {
        return None;
    }
    let mut q = p.to_vec();
    for (i, (x, y, _)) in q.iter_mut().enumerate() {
        *x += tau * (delta[2 * i] - alpha[i] * delta[wall]);
        *y += tau * delta[2 * i + 1];
    }
    Some(q)
}

pub fn polish(
    out: &mut Results<'_, '_>,
    end: Instant,
    lower_bound: f64,
    trial_start: Option<Vec<Pose>>,
) {
    if Instant::now() >= end || out.length <= lower_bound + 1e-9 {
        return;
    }
    let layout = out.layout;
    let cells: Vec<[Vec<Cell>; 2]> = layout
        .shapes
        .iter()
        .map(|s| [false, true].map(|turn| Cell::edges(s, turn)))
        .collect();
    let mut p = trial_start.unwrap_or_else(|| out.best.clone());
    let mut length = layout.length(&p);
    let mut radius = layout.req.width.min(length) / 45.;
    for _ in 0..16 {
        if Instant::now() >= end || out.failed || length <= lower_bound + 1e-9 {
            break;
        }
        let old = length;
        let limit = (old - lower_bound).min(6. * radius);
        let Some(mut q) = trial(layout, &p, &cells, radius, limit, None, end) else {
            break;
        };
        if !layout.normalize(&mut q) {
            break;
        }
        if layout.length(&q) < length && layout.feasible(&q) {
            out.publish(&q);
            length = layout.length(&q);
            p = q.clone();
        }
        if let Some(z) = layout.compact(&q)
            && layout.length(&z) < length
            && layout.feasible(&z)
        {
            out.publish(&z);
            length = layout.length(&z);
            p = z;
        }
        if length >= old - 1e-6 {
            break;
        }
        if old - length < radius * 0.08 {
            radius *= 0.5;
        }
    }
}

/// Open only enough room to carry a tightly packed layout through a
/// lower-precision search model. The optional numerical clearance is used
/// for re-import, never charged to the incumbent or output coordinates.
pub fn reopen(layout: &Layout, p: &[Pose], end: Instant, precision: f64) -> Option<Vec<Pose>> {
    if Instant::now() >= end {
        return None;
    }
    let length = layout.length(p);
    let cells: Vec<_> = layout
        .shapes
        .iter()
        .map(|s| [false, true].map(|d| Cell::edges(s, d)))
        .collect();
    let tau = layout.req.width.min(length) / 95.;
    let limit = (length * 0.009).min(3. * tau);
    let mut q = trial(layout, p, &cells, tau, limit, Some(precision), end)?;
    if !layout.normalize(&mut q) || (precision == 0. && !layout.feasible(&q)) {
        return None;
    }
    Some(q)
}

// Linear motion of each image is shared with its representative cell.
// Relative horizontal motion includes the unknown change in the period.
pub(super) fn circle_step(
    base: &Layout,
    p: &[Pose],
    cells: &[[Vec<Cell>; 2]],
    period: f64,
    tau: f64,
    limit: f64,
    end: Instant,
) -> Option<(Vec<Pose>, f64)> {
    let wall = 2 * p.len();
    let mut rows = Rows::default();
    let mut win = Window::default();
    rows.le([(wall, -1.)], 0.);
    rows.le([(wall, 1.)], limit / tau);
    for (i, &(x, y, d)) in p.iter().enumerate() {
        if Instant::now() >= end {
            return None;
        }
        let a = base.shape(i);
        let u = 2 * i;
        let v = u + 1;
        rows.le([(u, -1.)], 1.);
        rows.le([(u, 1.)], 1.);
        rows.le([(v, -1.)], (y / tau).min(1.));
        rows.le(
            [(v, 1.)],
            ((base.req.width - y - a.h).max(0.) / tau).min(1.),
        );
        // Self-images cannot intersect. Images at distance >=2 periods
        // stay separated because P_new >= max width + 2*tau.
        for (j, &(z, t, r)) in p[..i].iter().enumerate() {
            let b = base.shape(j);
            if t >= y + a.h + 2. * tau || y >= t + b.h + 2. * tau {
                continue;
            }
            let first = &cells[base.req.items[i].0][(d == 180) as usize];
            let second = &cells[base.req.items[j].0][(r == 180) as usize];
            for k in [-1., 0., 1.] {
                let dx = z - x + k * period;
                let da = dx / period;
                let range = [2. * tau + da.abs() * limit, 2. * tau];
                if dx >= a.w + range[0] || -dx >= b.w + range[0] {
                    continue;
                }
                for plane in win.for_pair(first, second, [dx, t - y], range, false, [0., 0.])? {
                    let [nx, ny] = plane.n;
                    rows.le(
                        [
                            (u, nx),
                            (v, ny),
                            (2 * j, -nx),
                            (2 * j + 1, -ny),
                            (wall, da * nx),
                        ],
                        plane.gap / tau,
                    );
                }
            }
        }
    }
    let step = rows.solve(end, wall, 0)?;
    if step[wall] <= 1e-9 || step.iter().any(|v| !v.is_finite()) {
        return None;
    }
    let new_period = period - step[wall] * tau;
    let mut q = p.to_vec();
    for (i, (x, y, _d)) in q.iter_mut().enumerate() {
        *x = (*x * (new_period / period) + step[2 * i] * tau).rem_euclid(new_period);
        *y = (*y + step[2 * i + 1] * tau).clamp(0., (base.req.width - base.shape(i).h).max(0.));
    }
    Some((q, new_period))
}

// Exact best phase over the finite collection of bounding-box starts.
// For a cut at sorted position i, earlier starts move one period right.
pub(super) fn unroll(base: &Layout, p: &[Pose], period: f64, copies: usize) -> Vec<Pose> {
    let mut order: Vec<_> = (0..p.len()).collect();
    order.sort_unstable_by(|&i, &j| p[i].0.total_cmp(&p[j].0));
    let mut best = f64::INFINITY;
    let mut left = 0.;
    let mut right = base.length(p);
    for i in order {
        let x = p[i].0;
        if right - x < best {
            left = x;
            best = right - x;
        }
        right = right.max(x + base.shape(i).w + period);
    }
    let mut ans = Vec::with_capacity(p.len() * copies);
    for k in 0..copies {
        for &(x, y, d) in p {
            let q = if x < left {
                x - left + period
            } else {
                x - left
            };
            ans.push((q + k as f64 * period, y, d));
        }
    }
    ans
}
