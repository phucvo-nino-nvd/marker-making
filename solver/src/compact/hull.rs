use std::cmp::Ordering;

/// Positive clearance and a unit normal pointing from B towards A. Both hulls are CCW.
/// The nearest point to the origin on A + (-B) gives the Euclidean separation.
pub(super) fn clearance(a: &[[f64; 2]], b: &[[f64; 2]]) -> Option<(f64, [f64; 2])> {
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
    use super::*;
    use crate::problem::convex_hull;

    #[test]
    fn parallel_edges_and_diagonal_gaps() {
        let a = [[0.0, 0.0], [2.0, -0.0], [2.0, 2.0], [0.0, 2.0]];
        for (dx, dy, expected) in [(0.0, 0.0, 0.0), (2.0, 1.0, 0.0), (3.0, 0.0, 1.0), (5.0, 6.0, 5.0)] {
            let b = a.map(|[x, y]| [x + dx, y + dy]);
            for (left, right) in [(&a, &b), (&b, &a)] {
                let result = clearance(left, right);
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
                let result = clearance(&a, &b);
                assert_eq!(result.is_some(), disjoint);
                if let Some((gap, normal)) = result {
                    let exact = edges.map(|(&p, &q)| super::super::closest([0.0, 0.0], p, q).0).fold(f64::INFINITY, f64::min);
                    assert!((gap - exact).abs() < 1e-10);
                    assert!(points.iter().all(|&v| dot2(v, normal) >= gap - 1e-12));
                }
            }
        }
    }
}
