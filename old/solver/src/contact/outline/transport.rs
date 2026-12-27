//! Extrapolate the projections of a chain of contacting pieces.
//! The inner loop acts on nonnegative contact forces and the outer
//! loop acts on bounded rigid displacements. All final decisions
//! still use exact tests of the original outlines.
use super::{Contact, Motion};
use super::super::dot;
use std::time::Instant;

fn weight(k: usize, rho: f64, last: f64) -> f64 {
    match k {
        0 => 1.,
        1 => 2. / (2. - rho * rho),
        _ => 4. / (4. - rho * rho * last),
    }
}

/// One forward and one backward pass make the force iteration
/// symmetric while its set of loaded constraints stays fixed.
fn forces(rows: &mut [Contact], v: &mut [Motion], deadline: Instant) -> bool {
    const STEPS: usize = 22;
    let mut previous = vec![0.; rows.len()];
    let mut omega = 1.;
    let mut active = Vec::with_capacity(rows.len() / 2);
    let mut before = vec![0.; rows.len()];
    for k in 0..STEPS {
        if Instant::now() >= deadline { return false; }
        for (x,r) in before.iter_mut().zip(&*rows) { *x = r.lambda; }
        for t in 0..3 {
            if t == 0 {
                active.clear();
                for (i,r) in rows.iter_mut().enumerate() {
                    r.project(v,0.0005);
                    if r.lambda > 0. || r.rhs + 0.03 >= dot(r.ja,v[r.a]) + dot(r.jb,v[r.b]) {
                        active.push(i);
                    }
                }
            } else {
                for &i in &active { rows[i].project(v,0.0005); }
            }
            for &i in active.iter().rev() { rows[i].project(v,0.0005); }
        }
        if k > 0 && k + 1 < STEPS {
            omega = weight(k,0.997,omega);
            for (r,&prev) in rows.iter_mut().zip(&previous) {
                if r.lambda == 0. {continue;}
                // A contact can push but cannot pull. Reapply just
                // the change so the motion stays equal to J^T lambda.
                let new = (omega*r.lambda - (omega-1.)*prev).max(0.);
                let delta = new - r.lambda;
                r.lambda = new;
                for h in 0..3 {
                    v[r.a][h] += delta*r.ja[h];
                    v[r.b][h] += delta*r.jb[h];
                }
            }
        }
        std::mem::swap(&mut before,&mut previous);
    }
    true
}

pub(super) struct Transport {
    velocity: Vec<Motion>,
    previous: f64,
    age: usize,
    omega: f64,
}

impl Transport {
    pub(super) fn new(n: usize) -> Self {
        Self { velocity: vec![[0.;3];n+1], previous: f64::INFINITY, age: 0, omega: 1. }
    }

    pub(super) fn next(&mut self, rows: &mut [Contact], v: &mut [Motion], end: Instant) -> bool {
        let cost = rows.iter().map(|r|r.rhs.max(0.).powi(2)).sum::<f64>();
        if !cost.is_finite() || !forces(rows,v,end) { return false; }
        // New active edges can invalidate extrapolation. Restart on a
        // rise in the actual violation energy after re-linearization.
        if cost > self.previous * 1.3 { self.age = 0; }
        let w = weight(self.age.saturating_sub(1),0.99,self.omega);
        for (m,u) in v.iter_mut().zip(&mut self.velocity) {
            for i in 0..3 { m[i] = 0.86*w*m[i] + (w-1.)*u[i]; }
            *u = m.map(|x| x*super::scale(*m));
        }
        self.omega = w;
        self.age += 1;
        self.previous = cost;
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn symmetric_sweeps_push_without_tension() {
        let n = 18;
        let mut rows = vec![Contact::new(0,n,[1.,0.,0.],[0.;3],-0.04)];
        for i in 1..n {
            rows.push(Contact::new(i,i-1,[1.,0.,0.],[-1.,0.,0.],0.04));
        }
        rows.push(Contact::new(n-1,n,[-1.,0.,0.],[0.;3],0.30));
        let mut v = vec![[0.;3];n+1];
        assert!(!forces(&mut rows,&mut v,Instant::now()));
        assert!(forces(&mut rows,&mut v,Instant::now()+std::time::Duration::from_secs(1)));
        assert!(v[n-1][0]>0.03 && v[0][0]<0.12);
        assert_eq!(v[n],[0.;3]);
        assert_eq!(rows.last().unwrap().lambda,0.);
        let mut check = vec![[0.;3];n+1];
        for row in &rows {
            assert!(row.lambda>=0.);
            for k in 0..3 {
                check[row.a][k]+=row.ja[k]*row.lambda;
                check[row.b][k]+=row.jb[k]*row.lambda;
            }
        }
        for (m,s) in v.iter().zip(&check) {
            assert!(m.iter().zip(s).all(|(x,y)|(x-y).abs()<1e-10));
        }
    }
}
