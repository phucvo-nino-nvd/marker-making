//! Reject a near-contact inequality only when another inequality or a
//! convex combination implies it throughout this QP's trust region.
use super::{Contact, Pivot};

#[derive(Clone, Copy)]
struct Plane {
    normal: [f64; 4],
    rhs: f64,
    index: usize,
}

impl Plane {
    fn cost(&self, other: &Self) -> f64 {
        self.normal
            .into_iter()
            .zip(other.normal)
            .map(|(x, y)| (x - y).abs())
            .sum()
    }
    fn implies(&self, r: &Self) -> bool {
        self.rhs - r.rhs >= self.cost(r)
    }
    fn bridge(&self, other: &Self, r: &Self) -> bool {
        if self.rhs.max(other.rhs) < r.rhs {
            return false;
        }
        // Maximize lambda * beta1 + (1-lambda) * beta2 minus an
        // L1 norm. Only the break points and endpoints can be needed.
        // The two endpoints were already checked by implies.
        for i in 0..4 {
            let delta = other.normal[i] - self.normal[i];
            if delta.abs() < 1e-14 {
                continue;
            }
            let t = (r.normal[i] - self.normal[i]) / delta;
            if !(0. < t && t < 1.) {
                continue;
            }
            let budget = (other.rhs - self.rhs).mul_add(t, self.rhs) - r.rhs;
            if budget < 0. {
                continue;
            }
            let mut distance = 0.;
            for j in 0..4 {
                let d = other.normal[j] - self.normal[j];
                distance += d.mul_add(t, self.normal[j] - r.normal[j]).abs();
            }
            if budget >= distance + 1e-12 {
                return true;
            }
        }
        false
    }
}

fn minimal(planes: &mut [Plane], kept: &mut Vec<Plane>) {
    kept.clear();
    planes.sort_unstable_by(|p, q| q.rhs.total_cmp(&p.rhs));
    'next: for p in planes {
        if p.rhs <= -p.normal.iter().map(|x| x.abs()).sum::<f64>() - 1e-12 {
            continue;
        }
        if kept.iter().any(|a| a.implies(p)) {
            continue;
        }
        if kept.len() <= 18 {
            for (i, q) in kept.iter().enumerate() {
                for r in &kept[..i] {
                    if q.bridge(r, p) {
                        continue 'next;
                    }
                }
            }
        }
        kept.push(*p);
    }
}

/// Each contact uses a relative horizontal and vertical displacement,
/// and two scaled rotations. The moving wall changes the relative x by
/// at most |alpha_i - alpha_j| times the permitted contraction.
pub(super) fn retain(rows: &mut Vec<Contact>, pivots: &[Pivot], width: f64, excess: f64, radius: f64) {
    let n = pivots.len();
    let angle = |i: usize| (radius * 0.4).min(0.025 / pivots[i].inv);
    let alpha = |i: usize| (pivots[i].center[0] / width).clamp(0., 1.);
    let d = excess.min(5. * radius);
    let mut flags = vec![true; rows.len()];
    let mut at = 0;
    let mut pending = Vec::new();
    let mut kept = Vec::new();
    while at < rows.len() {
        let a = rows[at].a;
        let b = rows[at].b;
        if a == n || b == n {
            at += 1;
            continue;
        }
        let (i, j) = (a.min(b), a.max(b));
        let mut to = at + 1;
        while to < rows.len() {
            let (k, l) = (rows[to].a, rows[to].b);
            if (k.min(l), k.max(l)) != (i, j) {
                break;
            }
            to += 1;
        }
        if to > at + 1 {
            let sx = 2. * radius + (alpha(i) - alpha(j)).abs() * d;
            pending.clear();
            for index in at..to {
                let q = &rows[index];
                let (x, y) = if q.a == i { (q.ja, q.jb) } else { (q.jb, q.ja) };
                if x[0] != -y[0] || x[1] != -y[1] {
                    continue;
                }
                let normal = [sx * x[0], 2. * radius * x[1], angle(i) * x[2], angle(j) * y[2]];
                pending.push(Plane {
                    index,
                    normal,
                    rhs: q.rhs,
                });
                flags[index] = false;
            }
            minimal(&mut pending, &mut kept);
            for cell in &kept {
                flags[cell.index] = true;
            }
        }
        at = to;
    }
    let mut keep = flags.into_iter();
    rows.retain(|_| keep.next().unwrap());
}

#[cfg(test)]
mod tests {
    use super::*;
    fn tile(normal: [f64; 4], rhs: f64, index: usize) -> Plane {
        Plane { normal, rhs, index }
    }
    #[test]
    fn intermediate_contact_needs_two_extreme_levers() {
        let left = tile([1., 0., -0.5, 0.25], 0.5, 0);
        let right = tile([1., 0., 0.5, -0.25], 0.5, 1);
        let middle = tile([1., 0., 0., 0.], 0.4, 2);
        assert!(!left.implies(&middle) && !right.implies(&middle));
        assert!(left.bridge(&right, &middle));
        assert!(!left.bridge(&right, &tile([1., 0.2, 0., 0.], 0.4, 3)));
        let mut kept = vec![];
        minimal(&mut [left, right, middle], &mut kept);
        assert_eq!(kept.len(), 2);
    }
    #[test]
    fn raw_and_filtered_halfspaces_agree_for_bounded_steps() {
        use rand::{RngExt, SeedableRng};
        let mut rng = rand::rngs::Xoshiro256PlusPlus::seed_from_u64(102);
        let mut removed = 0;
        for _ in 0..12 {
            let mut planes = (0..35)
                .map(|index| {
                    let x = rng.random_range(-1.0..1.);
                    let n = rng.random_range(-0.05..0.05);
                    tile([1., n, x, -0.35 * x + n], rng.random_range(-1.2..0.02), index)
                })
                .collect::<Vec<_>>();
            let mut out = vec![];
            minimal(&mut planes, &mut out);
            removed += planes.len() - out.len();
            for _ in 0..750 {
                let v: [f64; 4] = std::array::from_fn(|_| rng.random_range(-1.0..1.));
                let ok = |p: &Plane| p.normal.into_iter().zip(v).map(|(a, b)| a * b).sum::<f64>() >= p.rhs;
                assert_eq!(out.iter().all(ok), planes.iter().all(ok));
            }
        }
        assert!(removed > 100);
    }
}
