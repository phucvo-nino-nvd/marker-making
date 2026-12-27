//! Exact (f64) re-validation of a final layout, independent of the f32 collision engine.
//!
//! The optimiser works on inflated f32 shapes. Before anything is written we recompute every placed piece from
//! the ORIGINAL input coordinates in f64 and check the official rules ourselves: inside the sheet, and at least
//! `GAP` mm between any two pieces. Pieces that fail are dropped (and with them as few sets as possible).

use crate::problem::{cross, Problem, Shape, GAP};

#[derive(Debug, Clone)]
pub struct Placed {
    pub type_idx: usize,
    /// rotation angle (radians) and translation applied to the input coordinates: q = R(theta) p + t
    pub theta: f64,
    pub t: [f64; 2],
    pub geom: PlacedGeom,
    pub bbox: [f64; 4], // x_min, y_min, x_max, y_max
}

#[derive(Debug, Clone)]
pub enum PlacedGeom {
    Poly(Vec<[f64; 2]>),
    Circle { c: [f64; 2], r: f64 },
}

impl Placed {
    pub fn new(problem: &Problem, type_idx: usize, theta: f64, t: [f64; 2]) -> Placed {
        let (s, c) = theta.sin_cos();
        let geom = match &problem.types[type_idx].shape {
            Shape::Polygon(v) => PlacedGeom::Poly(
                v.iter()
                    .map(|p| [c * p[0] - s * p[1] + t[0], s * p[0] + c * p[1] + t[1]])
                    .collect(),
            ),
            Shape::Circle(r) => PlacedGeom::Circle { c: t, r: *r },
        };
        let bbox = match &geom {
            PlacedGeom::Poly(v) => {
                let mut b = [f64::INFINITY, f64::INFINITY, f64::NEG_INFINITY, f64::NEG_INFINITY];
                for p in v {
                    b[0] = b[0].min(p[0]);
                    b[1] = b[1].min(p[1]);
                    b[2] = b[2].max(p[0]);
                    b[3] = b[3].max(p[1]);
                }
                b
            }
            PlacedGeom::Circle { c, r } => [c[0] - r, c[1] - r, c[0] + r, c[1] + r],
        };
        Placed { type_idx, theta, t, geom, bbox }
    }
}

/// Rotates every polygon by its own tiny angle (i+1)·eps about its vertex centroid (a rigid move, at most ~2e-3 mm).
///
/// The organisers' checker (btc worker, segment test `ft`) re-fits each pose and then treats two segments as
/// intersecting when they are numerically parallel (|cross| <= 1e-12, unnormalised), their boxes overlap and an endpoint
/// lies in both boxes, however far apart they really are. Copies of a piece at rotation exactly 0 or pi come back
/// bit-exact from that fit, so their edges are exactly parallel, and about 2 % of our layouts failed there although
/// every gap held. Distinct angles make every pair of edges from different pieces non-parallel by >= eps radians.
pub fn jitter(problem: &Problem, placed: &[Placed]) -> Vec<Placed> {
    let mut r_max = 1.0f64;
    for p in placed {
        if let PlacedGeom::Poly(v) = &p.geom {
            let c = centroid(v);
            for q in v {
                r_max = r_max.max((q[0] - c[0]).hypot(q[1] - c[1]));
            }
        }
    }
    let eps = 1e-9f64.min(2e-3 / (r_max * placed.len().max(1) as f64));
    placed
        .iter()
        .enumerate()
        .map(|(i, p)| match &p.geom {
            PlacedGeom::Poly(v) => {
                let c = centroid(v);
                let d = eps * (i + 1) as f64;
                let (s, co) = d.sin_cos();
                let (x, y) = (p.t[0] - c[0], p.t[1] - c[1]);
                let trial = Placed::new(problem, p.type_idx, p.theta + d, [c[0] + co * x - s * y, c[1] + s * x + co * y]);
                if trial.bbox[0] < 0.0 || trial.bbox[1] < 0.0 || trial.bbox[2] > problem.length || trial.bbox[3] > problem.width {
                    // A legally edge-touching polygon can have no room for a rotation.
                    p.clone()
                } else {
                    trial
                }
            }
            PlacedGeom::Circle { .. } => p.clone(),
        })
        .collect()
}

fn centroid(v: &[[f64; 2]]) -> [f64; 2] {
    let n = v.len().max(1) as f64;
    [v.iter().map(|p| p[0]).sum::<f64>() / n, v.iter().map(|p| p[1]).sum::<f64>() / n]
}

/// Emulates the false positive of the organisers' segment test `ft` (see `jitter`), with a 10x wider parallel threshold.
pub fn official_parallel_quirk(a: &[[f64; 2]], b: &[[f64; 2]]) -> bool {
    const PARALLEL: f64 = 1e-11;
    let in_box = |p: [f64; 2], s: [f64; 2], e: [f64; 2]| {
        p[0] >= s[0].min(e[0]) - 1e-9 && p[0] <= s[0].max(e[0]) + 1e-9 && p[1] >= s[1].min(e[1]) - 1e-9 && p[1] <= s[1].max(e[1]) + 1e-9
    };
    let (na, nb) = (a.len(), b.len());
    for i in 0..na {
        let (t, n) = (a[i], a[(i + 1) % na]);
        for j in 0..nb {
            let (e, s) = (b[j], b[(j + 1) % nb]);
            if t[0].max(n[0]) < e[0].min(s[0]) - 1e-5
                || e[0].max(s[0]) < t[0].min(n[0]) - 1e-5
                || t[1].max(n[1]) < e[1].min(s[1]) - 1e-5
                || e[1].max(s[1]) < t[1].min(n[1]) - 1e-5
            {
                continue;
            }
            let m = (n[0] - t[0]) * (s[1] - e[1]) - (n[1] - t[1]) * (s[0] - e[0]);
            if m.abs() <= PARALLEL && [t, n, e, s].iter().any(|&p| in_box(p, t, n) && in_box(p, e, s)) {
                return true;
            }
        }
    }
    false
}

fn on_segment(p: [f64; 2], a: [f64; 2], b: [f64; 2]) -> bool {
    p[0] >= a[0].min(b[0]) && p[0] <= a[0].max(b[0]) && p[1] >= a[1].min(b[1]) && p[1] <= a[1].max(b[1])
}

/// Closed segments ab and cd share at least one point.
fn segments_intersect(a: [f64; 2], b: [f64; 2], c: [f64; 2], d: [f64; 2]) -> bool {
    let d1 = cross(c, d, a);
    let d2 = cross(c, d, b);
    let d3 = cross(a, b, c);
    let d4 = cross(a, b, d);
    if ((d1 > 0.0 && d2 < 0.0) || (d1 < 0.0 && d2 > 0.0)) && ((d3 > 0.0 && d4 < 0.0) || (d3 < 0.0 && d4 > 0.0)) {
        return true;
    }
    (d1 == 0.0 && on_segment(a, c, d))
        || (d2 == 0.0 && on_segment(b, c, d))
        || (d3 == 0.0 && on_segment(c, a, b))
        || (d4 == 0.0 && on_segment(d, a, b))
}

fn point_seg_dist2(p: [f64; 2], a: [f64; 2], b: [f64; 2]) -> f64 {
    let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
    let len2 = dx * dx + dy * dy;
    let u = if len2 > 0.0 { (((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2).clamp(0.0, 1.0) } else { 0.0 };
    let (qx, qy) = (a[0] + u * dx - p[0], a[1] + u * dy - p[1]);
    qx * qx + qy * qy
}

/// Even-odd ray casting; boundary points count as inside (conservative for our use).
fn point_in_polygon(p: [f64; 2], poly: &[[f64; 2]]) -> bool {
    let n = poly.len();
    let mut inside = false;
    let mut j = n - 1;
    for i in 0..n {
        let (a, b) = (poly[j], poly[i]);
        if point_seg_dist2(p, a, b) == 0.0 {
            return true;
        }
        if (a[1] > p[1]) != (b[1] > p[1]) {
            let x = (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0];
            if p[0] < x {
                inside = !inside;
            }
        }
        j = i;
    }
    inside
}

/// Minimum distance between two polygons (0 if they intersect or one contains the other).
fn poly_poly_distance(a: &[[f64; 2]], b: &[[f64; 2]], cutoff: f64) -> f64 {
    let (na, nb) = (a.len(), b.len());
    let mut best2 = f64::INFINITY;
    let cut2 = cutoff * cutoff;
    for i in 0..na {
        let (p1, p2) = (a[i], a[(i + 1) % na]);
        let (ax0, ax1) = (p1[0].min(p2[0]) - cutoff, p1[0].max(p2[0]) + cutoff);
        let (ay0, ay1) = (p1[1].min(p2[1]) - cutoff, p1[1].max(p2[1]) + cutoff);
        for j in 0..nb {
            let (q1, q2) = (b[j], b[(j + 1) % nb]);
            // segments whose expanded bboxes do not meet are farther apart than `cutoff`
            if q1[0].max(q2[0]) < ax0 || q1[0].min(q2[0]) > ax1 || q1[1].max(q2[1]) < ay0 || q1[1].min(q2[1]) > ay1 {
                continue;
            }
            if segments_intersect(p1, p2, q1, q2) {
                return 0.0;
            }
            let d = point_seg_dist2(p1, q1, q2)
                .min(point_seg_dist2(p2, q1, q2))
                .min(point_seg_dist2(q1, p1, p2))
                .min(point_seg_dist2(q2, p1, p2));
            if d < best2 {
                best2 = d;
            }
        }
    }
    if point_in_polygon(a[0], b) || point_in_polygon(b[0], a) {
        return 0.0;
    }
    if best2 > cut2 { cutoff } else { best2.sqrt() }
}

fn circle_poly_distance(c: [f64; 2], r: f64, poly: &[[f64; 2]]) -> f64 {
    if point_in_polygon(c, poly) {
        return 0.0;
    }
    let n = poly.len();
    let mut best2 = f64::INFINITY;
    for i in 0..n {
        best2 = best2.min(point_seg_dist2(c, poly[i], poly[(i + 1) % n]));
    }
    (best2.sqrt() - r).max(0.0)
}

fn pair_distance(a: &Placed, b: &Placed, cutoff: f64) -> f64 {
    match (&a.geom, &b.geom) {
        (PlacedGeom::Poly(pa), PlacedGeom::Poly(pb)) => poly_poly_distance(pa, pb, cutoff),
        (PlacedGeom::Circle { c, r }, PlacedGeom::Poly(p)) | (PlacedGeom::Poly(p), PlacedGeom::Circle { c, r }) => {
            circle_poly_distance(*c, *r, p)
        }
        (PlacedGeom::Circle { c: c1, r: r1 }, PlacedGeom::Circle { c: c2, r: r2 }) => {
            ((c1[0] - c2[0]).hypot(c1[1] - c2[1]) - r1 - r2).max(0.0)
        }
    }
}

pub struct Validation {
    /// per placed piece: passes every rule
    pub ok: Vec<bool>,
    pub min_clearance: f64,
}

/// Checks containment and the cutting gap, with a small safety margin over the official tolerance.
pub fn validate(problem: &Problem, placed: &[Placed]) -> Validation {
    const GAP_MARGIN: f64 = 1e-5; // we require >= GAP + 1e-5; the checker accepts >= GAP - 1e-6
    let need = GAP + GAP_MARGIN;
    let (l, w) = (problem.length, problem.width);
    let mut ok = vec![true; placed.len()];
    for (i, p) in placed.iter().enumerate() {
        let m = p.bbox[0].min(p.bbox[1]).min(l - p.bbox[2]).min(w - p.bbox[3]);
        // This is below half the rounding unit of the ten-decimal output coordinates.
        if m < -4e-11 {
            ok[i] = false;
        }
    }
    // sweep over x to find candidate pairs whose bounding boxes come within `need`
    let mut order: Vec<usize> = (0..placed.len()).collect();
    order.sort_by(|&a, &b| placed[a].bbox[0].total_cmp(&placed[b].bbox[0]));
    let mut min_clearance = f64::INFINITY;
    for (k, &i) in order.iter().enumerate() {
        let bi = placed[i].bbox;
        for &j in &order[k + 1..] {
            let bj = placed[j].bbox;
            if bj[0] > bi[2] + need {
                break;
            }
            if bj[1] > bi[3] + need || bi[1] > bj[3] + need {
                continue;
            }
            let d = pair_distance(&placed[i], &placed[j], need + 1.0);
            min_clearance = min_clearance.min(d);
            let quirk = match (&placed[i].geom, &placed[j].geom) {
                (PlacedGeom::Poly(a), PlacedGeom::Poly(b)) => d >= need && official_parallel_quirk(a, b),
                _ => false,
            };
            if quirk {
                log::warn!("[VAL] pieces {i} and {j} would fail the organisers' parallel-segment test");
            }
            if d < need || quirk {
                ok[i] = false;
                ok[j] = false;
            }
        }
    }
    Validation { ok, min_clearance }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::problem::PieceType;

    /// A triangle and its 180° copy whose diagonal edges face each other 1.25 mm apart, partly overlapping.
    fn dimer() -> (Problem, Vec<Placed>) {
        let a = vec![[0.0, 0.0], [80.0, 60.0], [0.0, 60.0]];
        let problem = Problem {
            length: 6000.0,
            width: 1500.0,
            types: vec![PieceType { id: "t".into(), quantity: 1, area: 2400.0, shape: Shape::Polygon(a) }],
        };
        let shift = [100.0 + 80.0 + 1.25 * 0.6 + 8.0, 100.0 + 60.0 - 1.25 * 0.8 + 6.0];
        let placed = vec![Placed::new(&problem, 0, 0.0, [100.0, 100.0]), Placed::new(&problem, 0, std::f64::consts::PI, shift)];
        (problem, placed)
    }

    #[test]
    fn exact_dimer_is_flagged() {
        let (problem, placed) = dimer();
        let v = validate(&problem, &placed);
        // validate() caps its distance query at GAP + 1.00001. Verify
        // the actual geometric clearance independently in either build.
        let distance = pair_distance(&placed[0], &placed[1], f64::INFINITY);
        assert!((distance - 1.25).abs() < 1e-9, "real gap {distance}");
        assert!(v.min_clearance > GAP);
        assert!(!v.ok[0] && !v.ok[1]);
    }

    #[test]
    fn jitter_avoids_the_quirk_and_keeps_the_gap() {
        let (problem, placed) = dimer();
        let j = jitter(&problem, &placed);
        let v = validate(&problem, &j);
        assert!(v.ok[0] && v.ok[1]);
        for (p, q) in placed.iter().zip(&j) {
            let (PlacedGeom::Poly(a), PlacedGeom::Poly(b)) = (&p.geom, &q.geom) else { panic!() };
            let moved = a.iter().zip(b).map(|(x, y)| (x[0] - y[0]).hypot(x[1] - y[1])).fold(0.0, f64::max);
            assert!(moved > 0.0 && moved < 2e-3, "moved {moved}");
        }
    }
}
