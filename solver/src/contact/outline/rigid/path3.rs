//! A primal-dual step on the sparse panel contact graph. Eliminate
//! independent slacks and multipliers, reuse the 3-by-3 block factor
//! for both right hand sides of a predictor-corrector iteration.
mod graph3;
use super::super::super::dot;
use super::{Contact, Instant, Motion, Pivot};
use graph3::Graph;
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
}
