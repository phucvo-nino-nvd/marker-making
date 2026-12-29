//! A primal-dual step on the sparse panel contact graph. Eliminate
//! independent slacks and multipliers, reuse the 3-by-3 block factor
//! for both right hand sides of a predictor-corrector iteration.
use super::super::super::dot;
use super::{Contact, Instant, Motion, Pivot};
struct Constraint {
    i: usize,
    j: usize,
    a: Motion,
    b: Motion,
    wall: f64,
    rhs: f64,
    s: f64,
    z: f64,
    error: f64,
    ds: f64,
    dz: f64,
}
fn add(x: &mut Motion, u: Motion, v: f64) {
    for k in 0..3 {
        x[k] += u[k] * v;
    }
}
impl Constraint {
    fn make(i: usize, j: usize, a: Motion, b: Motion, wall: f64, rhs: f64) -> Self {
        // Start strictly inside the slack and dual cones even when
        // the current geometry is exactly on a supporting plane.
        let s = (-rhs).max(0.045);
        Self {
            i,
            j,
            a,
            b,
            wall,
            rhs,
            s,
            z: 0.001 / s,
            error: 0.,
            ds: 0.,
            dz: 0.,
        }
    }
    #[inline]
    fn linear(&self, x: &[Motion], n: usize) -> f64 {
        dot(x[self.i], self.a) + dot(x[self.j], self.b) + x[n][0] * self.wall
    }
    #[inline]
    fn adjoint(&self, y: &mut [Motion], n: usize, c: f64) {
        add(&mut y[self.i], self.a, c);
        if self.j != n {
            add(&mut y[self.j], self.b, c);
        }
        y[n][0] += c * self.wall;
    }
    fn contribute(&self, g: &mut Graph, n: usize) {
        let w = self.z / self.s;
        g.outer(self.i, self.i, self.a, self.a, w);
        if self.j != n {
            g.outer(self.j, self.j, self.b, self.b, w);
            g.outer(self.i, self.j, self.a, self.b, w);
        }
        if self.wall != 0. {
            let c = [self.wall, 0., 0.];
            g.outer(n, n, c, c, w);
            g.outer(n, self.i, c, self.a, w);
            if self.j != n {
                g.outer(n, self.j, c, self.b, w);
            }
        }
    }
}

// With s=Jx-b, z>=0, the diagonal added by the slacks is z/s.
// First predict the complementarity gap, then include the centering
// and second-order terms. Both directions use the same factor.
fn step(
    g: &Graph,
    rows: &mut [Constraint],
    n: usize,
    start: &[Motion],
    mu: Option<f64>,
) -> Option<(Vec<Motion>, f64, f64)> {
    let mut v = start.to_vec();
    for r in &*rows {
        let c = mu.map_or(0., |m| m - r.ds * r.dz);
        r.adjoint(&mut v, n, (c - r.z * r.error) / r.s);
    }
    g.solve(&mut v)?;
    let (mut px, mut pz) = (1.0_f64, 1.0_f64);
    for r in rows {
        let c = mu.map_or(0., |m| m - r.ds * r.dz);
        r.ds = r.linear(&v, n) + r.error;
        r.dz = (c - r.z * r.ds) / r.s - r.z;
        if r.ds < 0. {
            px = px.min(-r.s / r.ds);
        }
        if r.dz < 0. {
            pz = pz.min(-r.z / r.dz);
        }
    }
    Some((v, px, pz))
}

pub(super) fn proposal(
    pivots: &[Pivot],
    rows: &[Contact],
    width: f64,
    excess: f64,
    radius: f64,
    deadline: Instant,
) -> Option<(f64, Vec<Motion>)> {
    let n = pivots.len();
    let max_step = excess.min(5. * radius);
    if n == 0 || !(max_step > 0. && max_step.is_finite() && width > 0.) || Instant::now() >= deadline {
        return None;
    }
    let alpha: Vec<_> = pivots
        .iter()
        .map(|p| (p.center[0] / width).clamp(0., 1.))
        .collect();
    if rows.is_empty() {
        return Some((max_step, alpha.iter().map(|a| [-a * max_step, 0., 0.]).collect()));
    }
    let mut g = Graph::new(n, rows.iter().map(|r| (r.a, r.b)), deadline)?;
    let mut faces = Vec::with_capacity(6 * n + rows.len() + 2);
    for r in rows {
        let (b, w) = if r.b < n {
            (r.jb, -r.ja[0] * alpha[r.a] - r.jb[0] * alpha[r.b])
        } else {
            ([0.; 3], r.jb[0] - r.ja[0] * alpha[r.a])
        };
        faces.push(Constraint::make(r.a, r.b, r.ja, b, w, r.rhs));
    }
    for (i, p) in pivots.iter().enumerate() {
        for (k, cap) in [radius, radius, (radius * 0.4).min(0.025 / p.inv)]
            .into_iter()
            .enumerate()
        {
            for sign in [-1., 1.] {
                let mut a = [0.; 3];
                a[k] = sign;
                faces.push(Constraint::make(i, n, a, [0.; 3], 0., -cap));
            }
        }
    }
    faces.push(Constraint::make(n, n, [1., 0., 0.], [0.; 3], 0., 0.));
    faces.push(Constraint::make(n, n, [-1., 0., 0.], [0.; 3], 0., -max_step));
    let mut diag = vec![[0.08 / n as f64; 3]; n + 1];
    diag[n] = [1e-7, 1., 1.];
    let mut x = vec![[0.; 3]; n + 1];
    let mut start = x.clone();
    for iter in 0..26 {
        if Instant::now() >= deadline {
            return None;
        }
        let (mut gap, mut primal) = (0., 0.0_f64);
        for r in &mut faces {
            r.error = r.linear(&x, n) - r.rhs - r.s;
            gap += r.s * r.z;
            primal = primal.max(r.error.abs());
        }
        if iter >= 3 && primal < 1e-6 && gap < 5e-5 {
            break;
        }
        if !gap.is_finite() || gap <= 0. {
            return None;
        }
        g.reset(&diag);
        for r in &faces {
            r.contribute(&mut g, n);
        }
        g.factor(deadline)?;
        for i in 0..=n {
            for k in 0..3 {
                start[i][k] = -diag[i][k] * x[i][k];
            }
        }
        start[n][0] += 1.;
        let (_, px, pz) = step(&g, &mut faces, n, &start, None)?;
        let gap_aff: f64 = faces.iter().map(|r| (r.s + px * r.ds) * (r.z + pz * r.dz)).sum();
        let mu = (gap_aff / gap).clamp(0., 1.).powi(3) * gap / faces.len() as f64;
        let (v, px, pz) = step(&g, &mut faces, n, &start, Some(mu))?;
        let a = 0.994 * px;
        let b = 0.994 * pz;
        for (r, p) in x.iter_mut().zip(v) {
            add(r, p, a);
        }
        for r in &mut faces {
            r.s += a * r.ds;
            r.z += b * r.dz;
            if !(r.s > 0. && r.z > 0.) {
                return None;
            }
        }
    }
    if !x.iter().flatten().all(|t| t.is_finite()) || faces.iter().any(|r| r.rhs - r.linear(&x, n) > 0.005) {
        return None;
    }
    let d = x.pop()?[0].clamp(0., max_step);
    for (v, a) in x.iter_mut().zip(alpha) {
        v[0] -= a * d;
    }
    Some((d, x))
}

// Symmetric positive definite normal equations, with three variables
// per marker piece. The moving wall always goes last. Build the
// elimination pattern once for each frozen set of contact gradients.
type Block = [Motion; 3];
const ZERO: Block = [[0.; 3]; 3];
const NONE: usize = usize::MAX;

#[inline]
fn inverse_cholesky(x: Block) -> Option<Block> {
    let a = x[0][0].sqrt().recip();
    let b = x[1][0] * a;
    let c = (x[1][1] - b * b).sqrt().recip();
    let d = x[2][0] * a;
    let e = (x[2][1] - b * d) * c;
    let f = (x[2][2] - d * d - e * e).sqrt().recip();
    if !(a.is_finite() && c.is_finite() && f.is_finite()) {
        return None;
    }
    Some([
        [a, 0., 0.],
        [-b * a * c, c, 0.],
        [(e * b * c - d) * a * f, -e * c * f, f],
    ])
}
#[inline]
fn product(a: Block, b: Block) -> Block {
    let mut out = ZERO;
    for i in 0..3 {
        for j in 0..3 {
            out[i][j] = dot(a[i], b[j]);
        }
    }
    out
}
#[inline]
fn apply(a: Block, v: Motion) -> Motion {
    [dot(a[0], v), dot(a[1], v), dot(a[2], v)]
}
#[inline]
fn at(a: Block, x: Motion) -> Motion {
    let mut y = [0.; 3];
    for i in 0..3 {
        for k in 0..3 {
            y[k] += a[i][k] * x[i];
        }
    }
    y
}
#[inline]
fn minus(a: &mut Motion, b: Motion) {
    for k in 0..3 {
        a[k] -= b[k];
    }
}

struct Front {
    pivot: usize,
    links: Vec<(usize, usize)>,
    targets: Vec<usize>,
}

struct Graph {
    fronts: Vec<Front>,
    rank: Vec<usize>,
    slot: Vec<usize>,
    blocks: Vec<Block>,
}
impl Graph {
    fn new(n: usize, pairs: impl Iterator<Item = (usize, usize)>, end: Instant) -> Option<Self> {
        let m = n + 1;
        if !(1..=1400).contains(&n) {
            return None;
        }
        let mut slot = vec![NONE; m * m];
        let mut next = vec![Vec::new(); m];
        let mut entries = m;
        let edge = |i: usize, j: usize, slot: &mut [usize], next: &mut [Vec<usize>], entries: &mut usize| {
            if i != j && slot[i * m + j] == NONE {
                slot[i * m + j] = *entries;
                slot[j * m + i] = *entries;
                next[i].push(j);
                next[j].push(i);
                *entries += 1;
            }
        };
        for i in 0..m {
            slot[i * m + i] = i;
            edge(i, n, &mut slot, &mut next, &mut entries);
        }
        for (i, j) in pairs {
            if i >= m || j >= m {
                return None;
            }
            edge(i, j, &mut slot, &mut next, &mut entries);
        }
        let mut rank = vec![NONE; m];
        let mut fronts = Vec::with_capacity(m);
        let mut work = 0;
        for k in 0..m {
            if Instant::now() >= end {
                return None;
            }
            let i = if k == n {
                n
            } else {
                (0..n)
                    .filter(|&a| rank[a] == NONE)
                    .min_by_key(|&a| next[a].len())?
            };
            rank[i] = k;
            let nodes = std::mem::take(&mut next[i]);
            work += nodes.len() * (nodes.len() + 1) / 2;
            if work > 450000 || entries > 90000 {
                return None;
            }
            for (pos, &j) in nodes.iter().enumerate() {
                let p = next[j].iter().position(|&a| a == i)?;
                next[j].swap_remove(p);
                for &h in &nodes[..pos] {
                    edge(j, h, &mut slot, &mut next, &mut entries);
                }
            }
            let links = nodes.into_iter().map(|j| (j, slot[i * m + j])).collect();
            fronts.push(Front {
                pivot: i,
                links,
                targets: Vec::new(),
            });
        }
        for f in &mut fronts {
            f.links.sort_unstable_by_key(|&(j, _)| rank[j]);
            f.targets.reserve(f.links.len() * (f.links.len() + 1) / 2);
            for (pos, &(j, _)) in f.links.iter().enumerate() {
                for &(k, _) in &f.links[..=pos] {
                    f.targets.push(slot[j * m + k]);
                }
            }
        }
        Some(Self {
            fronts,
            rank,
            slot,
            blocks: vec![ZERO; entries],
        })
    }
    fn reset(&mut self, diag: &[Motion]) {
        self.blocks.fill(ZERO);
        for (i, d) in diag.iter().enumerate() {
            for k in 0..3 {
                self.blocks[i][k][k] = d[k];
            }
        }
    }
    // Add only the triangle below the diagonal in elimination order.
    #[inline]
    fn outer(&mut self, i: usize, j: usize, a: Motion, b: Motion, w: f64) {
        let at = self.slot[i * self.rank.len() + j];
        let (a, b) = if self.rank[i] >= self.rank[j] {
            (a, b)
        } else {
            (b, a)
        };
        let block = &mut self.blocks[at];
        for k in 0..3 {
            let t = w * a[k];
            for h in 0..3 {
                block[k][h] += t * b[h];
            }
        }
    }
    fn factor(&mut self, end: Instant) -> Option<()> {
        let a = &mut self.blocks;
        for (r, f) in self.fronts.iter().enumerate() {
            if r % 48 == 0 && Instant::now() >= end {
                return None;
            }
            let l = inverse_cholesky(a[f.pivot])?;
            a[f.pivot] = l;
            let mut k = 0;
            for (pos, &(_, slot)) in f.links.iter().enumerate() {
                let b = product(a[slot], l);
                a[slot] = b;
                for &(_, other) in &f.links[..=pos] {
                    let c = product(b, a[other]);
                    let v = &mut a[f.targets[k]];
                    k += 1;
                    for j in 0..3 {
                        minus(&mut v[j], c[j]);
                    }
                }
            }
        }
        Some(())
    }
    fn solve(&self, b: &mut [Motion]) -> Option<()> {
        let a = &self.blocks;
        for f in &self.fronts {
            let i = f.pivot;
            let p = apply(a[i], b[i]);
            b[i] = p;
            for &(j, s) in &f.links {
                minus(&mut b[j], apply(a[s], p));
            }
        }
        for f in self.fronts.iter().rev() {
            let i = f.pivot;
            let mut y = b[i];
            for &(j, s) in &f.links {
                minus(&mut y, at(a[s], b[j]));
            }
            b[i] = at(a[i], y);
        }
        b.iter().flatten().all(|x| x.is_finite()).then_some(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;
    #[test]
    fn shared_wall_and_two_sided_chain() {
        let p = [15., 50., 85.].map(|x| Pivot {
            center: [x, 10.],
            inv: 0.04,
        });
        let t = Instant::now() + Duration::from_secs(1);
        let x = [1., 0., 0.];
        let y = [-1., 0., 0.];
        let mut constraints = [
            Contact::new(0, 3, x, [0.; 3], 0.04),
            Contact::new(0, 1, y, x, 1.04),
            Contact::new(1, 2, y, x, 2.04),
            Contact::new(2, 3, y, y, 0.04),
        ];
        for _ in 0..2 {
            let (d, v) = proposal(&p, &constraints, 100., 9., 8., t).unwrap();
            assert!((d - 3.).abs() < 0.05, "{d} {v:?}");
            assert!(v[0][0].abs() < 0.05 && (v[1][0] + 1.).abs() < 0.05 && (v[2][0] + 3.).abs() < 0.05);
            constraints.reverse();
        }
    }
    #[test]
    fn no_wall_advance_without_time_or_positive_room() {
        let p = [Pivot {
            center: [4., 8.],
            inv: 0.125,
        }];
        assert!(proposal(&p, &[], 10., 0., 2., Instant::now() + Duration::from_secs(1)).is_none());
        assert!(proposal(&p, &[], 10., 1., 2., Instant::now()).is_none());
        let (d, v) = proposal(&p, &[], 10., 1., 2., Instant::now() + Duration::from_secs(1)).unwrap();
        assert_eq!((d, v), (1., vec![[-0.4, 0., 0.]]));
    }

    #[test]
    fn sparse_fill_and_two_solutions_match_original_matrix() {
        let n = 26;
        let arcs: Vec<_> = (0..n)
            .flat_map(|i| [(i, (i + 1) % n), ((i + 7) % n, i), (i, n)])
            .collect();
        let end = Instant::now() + Duration::from_secs(1);
        let mut graph = Graph::new(n, arcs.iter().copied(), end).unwrap();
        let dir = |k: usize| {
            [
                (k as f64 + 0.2).cos(),
                (k as f64 * 0.31).sin(),
                0.7 - (k % 7) as f64 / 14.,
            ]
        };
        for pressure in [0.01, 0.7, 132.] {
            let diag = vec![[0.03, 0.3, 1.7]; n + 1];
            graph.reset(&diag);
            for (k, &(i, j)) in arcs.iter().enumerate() {
                let (u, v) = (dir(k), dir(k + 39));
                graph.outer(i, i, u, u, pressure);
                graph.outer(i, j, u, v, pressure);
                graph.outer(j, j, v, v, pressure);
            }
            graph.factor(end).unwrap();
            for phase in [8, 33] {
                let expected: Vec<_> = (0..=n).map(|k| dir(k + phase)).collect();
                let mut x = expected.clone();
                for (v, d) in x.iter_mut().zip(&diag) {
                    for k in 0..3 {
                        v[k] *= d[k];
                    }
                }
                for (k, &(i, j)) in arcs.iter().enumerate() {
                    let (u, v) = (dir(k), dir(k + 39));
                    let w = pressure * (dot(u, expected[i]) + dot(v, expected[j]));
                    for t in 0..3 {
                        x[i][t] += w * u[t];
                        x[j][t] += w * v[t];
                    }
                }
                graph.solve(&mut x).unwrap();
                let error = x
                    .iter()
                    .flatten()
                    .zip(expected.iter().flatten())
                    .map(|(a, b)| (a - b).abs())
                    .fold(0., f64::max);
                assert!(error < 1e-8, "{error}");
            }
        }
    }
    #[test]
    fn bad_patterns_and_indefinite_pivots_fail_without_a_step() {
        let end = Instant::now() + Duration::from_secs(1);
        assert!(Graph::new(1, [(1, 2)].into_iter(), end).is_none());
        assert!(Graph::new(2, std::iter::empty(), Instant::now()).is_none());
        let mut g = Graph::new(2, [(0, 1)].into_iter(), end).unwrap();
        g.reset(&[[-1., 1., 1.]; 3]);
        assert!(g.factor(end).is_none());
    }
}
