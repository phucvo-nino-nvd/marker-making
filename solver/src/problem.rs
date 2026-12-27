//! Input parsing and the exact (f64) description of the problem.

use anyhow::{bail, ensure, Context, Result};
use serde::Deserialize;
use std::path::Path;

/// Fixed sheets require 1 mm, order markers follow the zero-gap cutting rules.
pub const GAP: f64 = if cfg!(feature = "train-gap-1mm") { 1.0 } else { 0.0 };

#[derive(Debug, Clone)]
pub enum Shape {
    /// Counter-clockwise simple polygon, exactly as given in the input (mm).
    Polygon(Vec<[f64; 2]>),
    /// Circle of the given radius, centred on the origin.
    Circle(f64),
}

#[derive(Debug, Clone)]
pub struct PieceType {
    pub id: String,
    pub quantity: usize,
    pub shape: Shape,
    pub area: f64,
}

#[derive(Debug, Clone)]
pub struct Problem {
    pub length: f64, // L, along x
    pub width: f64,  // W, along y
    pub types: Vec<PieceType>,
}

#[derive(Deserialize)]
struct RawPiece {
    id: serde_json::Value,
    quantity: i64,
    vertices: Option<Vec<[f64; 2]>>,
    radius: Option<f64>,
}

#[derive(Deserialize)]
struct RawProblem {
    #[serde(rename = "L")]
    l: f64,
    #[serde(rename = "W")]
    w: f64,
    pieces: Vec<RawPiece>,
}

impl Problem {
    pub fn load(path: &Path) -> Result<Problem> {
        let text = std::fs::read_to_string(path).with_context(|| format!("reading {}", path.display()))?;
        let raw: RawProblem = serde_json::from_str(&text).context("parsing instance JSON")?;
        ensure!(raw.l > 0.0 && raw.w > 0.0, "sheet size must be positive");
        let mut types = Vec::new();
        for p in raw.pieces {
            // ids are strings in the statement; accept numbers too and keep their JSON text
            let id = match &p.id {
                serde_json::Value::String(s) => s.clone(),
                other => other.to_string(),
            };
            if p.quantity <= 0 {
                continue; // nothing to place for this type
            }
            let shape = match (p.vertices, p.radius) {
                (Some(mut v), None) => {
                    ensure!(v.len() >= 3, "piece {id}: polygon needs at least 3 vertices");
                    remove_large_drawing_offset(&mut v);
                    Shape::Polygon(v)
                }
                (None, Some(r)) => {
                    ensure!(r > 0.0, "piece {id}: radius must be positive");
                    Shape::Circle(r)
                }
                _ => bail!("piece {id}: exactly one of vertices / radius expected"),
            };
            let area = match &shape {
                Shape::Polygon(v) => polygon_area(v).abs(),
                Shape::Circle(r) => std::f64::consts::PI * r * r,
            };
            types.push(PieceType { id, quantity: p.quantity as usize, shape, area });
        }
        Ok(Problem { length: raw.l, width: raw.w, types })
    }

    /// Total area of one complete set (A_bo in the statement).
    pub fn set_area(&self) -> f64 {
        self.types.iter().map(|t| t.area * t.quantity as f64).sum()
    }

    pub fn pieces_per_set(&self) -> usize {
        self.types.iter().map(|t| t.quantity).sum()
    }

    /// Trivial area bound on the number of sets.
    pub fn area_upper_bound(&self) -> usize {
        let a = self.set_area();
        if a <= 0.0 {
            return 0;
        }
        (self.length * self.width / a).floor() as usize
    }
}

/// At 2^16 mm an f32 coordinate step reaches 0.0078125 mm. Use a local origin
/// for distant drawings before importing them into the f32 engine. A translation
/// preserves every allowed placement and the output contains the vertices in order.
fn remove_large_drawing_offset(vertices: &mut [[f64; 2]]) {
    let [x0, y0] = vertices[0];
    if x0.abs().max(y0.abs()) >= 65_536.0 {
        for [x, y] in vertices {
            *x -= x0;
            *y -= y0;
        }
    }
}

/// Signed shoelace area (positive for counter-clockwise).
pub fn polygon_area(v: &[[f64; 2]]) -> f64 {
    let Some(&[x0, y0]) = v.first() else { return 0.0 };
    let mut twice_area = 0.0;
    for edge in v[1..].windows(2) {
        let [x1, y1] = edge[0];
        let [x2, y2] = edge[1];
        twice_area += (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0);
    }
    twice_area * 0.5
}

/// Circumscribed regular polygon of a circle: the true circle lies inside it, so packing the polygon
/// without collisions guarantees the circle is collision free too. `k` vertices, CCW.
pub fn circumscribed_polygon(r: f64) -> Vec<[f64; 2]> {
    // enough vertices that the polygon sticks out by at most ~0.05 mm (capped for very large circles)
    let mut k = 16usize;
    while k < 128 && r * (1.0 / (std::f64::consts::PI / k as f64).cos() - 1.0) > 0.05 {
        k *= 2;
    }
    let rc = r / (std::f64::consts::PI / k as f64).cos() + 1e-4;
    (0..k)
        .map(|i| {
            let a = 2.0 * std::f64::consts::PI * i as f64 / k as f64;
            [rc * a.cos(), rc * a.sin()]
        })
        .collect()
}

impl PieceType {
    /// Boundary points used for extent computations (circle: its bounding square corners are not needed,
    /// a circle fits iff its diameter fits).
    fn extent_points(&self) -> Option<&[[f64; 2]]> {
        match &self.shape {
            Shape::Polygon(v) => Some(v),
            Shape::Circle(_) => None,
        }
    }

    /// A negative result requires a geometric impossibility, including rotations that
    /// lie between sampled angles. A true result allows the packing search to continue.
    pub fn fits_sheet(&self, l: f64, w: f64) -> bool {
        let Some(v) = self.extent_points() else {
            let Shape::Circle(r) = self.shape else { unreachable!() };
            return 2.0 * r <= l.min(w);
        };
        let mut bounds = [v[0][0], v[0][1], v[0][0], v[0][1]];
        for &[x, y] in v {
            bounds = [bounds[0].min(x), bounds[1].min(y), bounds[2].max(x), bounds[3].max(y)];
        }
        let [dx, dy] = [bounds[2] - bounds[0], bounds[3] - bounds[1]];
        if (dx <= l && dy <= w) || (dy <= l && dx <= w) {
            return true;
        }
        let tol = 1e-9 + 64.0 * f64::EPSILON * bounds.into_iter().map(f64::abs).fold(l.max(w), f64::max);
        let hull = convex_hull(v);
        let diagonal = l.hypot(w) + tol;
        for (i, a) in hull.iter().enumerate() {
            if hull[i + 1..].iter().any(|b| (b[0] - a[0]).hypot(b[1] - a[1]) > diagonal) {
                return false;
            }
        }
        // A convex polygon's minimum width is attained normal to one of its edges.
        // Any placement in the sheet must have width <= the shorter sheet side.
        hull.iter().enumerate().any(|(i, a)| {
            let b = hull[(i + 1) % hull.len()];
            let (dx, dy) = (b[0] - a[0], b[1] - a[1]);
            let len = dx.hypot(dy);
            let normal = [dy / len, -dx / len];
            let width = hull.iter().map(|p| ((p[0] - a[0]) * normal[0] + (p[1] - a[1]) * normal[1]).abs())
                .fold(0.0, f64::max);
            width <= l.min(w) + tol
        })
    }
}

pub(crate) fn cross(o: [f64; 2], a: [f64; 2], b: [f64; 2]) -> f64 {
    (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
}

/// Convex hull (Andrew's monotone chain), counter-clockwise, without collinear points.
pub fn convex_hull(points: &[[f64; 2]]) -> Vec<[f64; 2]> {
    let mut p: Vec<[f64; 2]> = points.to_vec();
    p.sort_by(|a, b| a[0].total_cmp(&b[0]).then(a[1].total_cmp(&b[1])));
    p.dedup();
    if p.len() < 3 {
        return p;
    }
    let mut h: Vec<[f64; 2]> = Vec::with_capacity(2 * p.len());
    for pass in 0..2 {
        let start = h.len();
        let iter: Box<dyn Iterator<Item = &[f64; 2]>> = if pass == 0 { Box::new(p.iter()) } else { Box::new(p.iter().rev()) };
        for &q in iter {
            while h.len() >= start + 2 && cross(h[h.len() - 2], h[h.len() - 1], q) <= 0.0 {
                h.pop();
            }
            h.push(q);
        }
        h.pop();
    }
    h
}

impl PieceType {
    /// Rotation (degrees) that puts the piece's minimum-area bounding rectangle parallel to the axes.
    pub fn min_rect_rotation_deg(&self) -> f64 {
        let Shape::Polygon(v) = &self.shape else { return 0.0 };
        let h = convex_hull(v);
        let mut best = (f64::INFINITY, 0.0);
        for i in 0..h.len() {
            let (a, b) = (h[i], h[(i + 1) % h.len()]);
            let e = (b[1] - a[1]).atan2(b[0] - a[0]);
            let (s, c) = (-e).sin_cos();
            let (mut x0, mut x1, mut y0, mut y1) = (f64::INFINITY, f64::NEG_INFINITY, f64::INFINITY, f64::NEG_INFINITY);
            for q in &h {
                let x = c * q[0] - s * q[1];
                let y = s * q[0] + c * q[1];
                x0 = x0.min(x);
                x1 = x1.max(x);
                y0 = y0.min(y);
                y1 = y1.max(y);
            }
            let area = (x1 - x0) * (y1 - y0);
            if area < best.0 - 1e-9 {
                best = (area, -e);
            }
        }
        best.1.to_degrees()
    }

    /// Does the piece, rotated by `deg` degrees, fit an `l` x `w` sheet (bounding box, small tolerance)?
    pub fn fits_at(&self, deg: f64, l: f64, w: f64) -> bool {
        let Shape::Polygon(v) = &self.shape else {
            let Shape::Circle(r) = self.shape else { unreachable!() };
            return 2.0 * r <= l.min(w);
        };
        let (s, c) = deg.to_radians().sin_cos();
        let (mut x0, mut x1, mut y0, mut y1) = (f64::INFINITY, f64::NEG_INFINITY, f64::INFINITY, f64::NEG_INFINITY);
        for p in v {
            let x = c * p[0] - s * p[1];
            let y = s * p[0] + c * p[1];
            x0 = x0.min(x);
            x1 = x1.max(x);
            y0 = y0.min(y);
            y1 = y1.max(y);
        }
        x1 - x0 <= l - 0.1 && y1 - y0 <= w - 0.1
    }

    /// Candidate rotations (degrees): the input orientation and the minimum-rectangle orientation, each in 90° steps.
    pub fn candidate_angles_deg(&self) -> Vec<f32> {
        let mut out: Vec<f64> = vec![];
        let r = self.min_rect_rotation_deg();
        for base in [0.0, r] {
            for k in 0..4 {
                let a = (base + 90.0 * k as f64).rem_euclid(360.0);
                if !out.iter().any(|&b| {
                    let d = (a - b).rem_euclid(360.0);
                    d.min(360.0 - d) < 0.5
                }) {
                    out.push(a);
                }
            }
        }
        out.into_iter().map(|a| a as f32).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rotated_rect(deg: f64) -> PieceType {
        let (s, c) = deg.to_radians().sin_cos();
        let v = [[0.0, 0.0], [300.0, 0.0], [300.0, 100.0], [0.0, 100.0]]
            .iter()
            .map(|p| [c * p[0] - s * p[1], s * p[0] + c * p[1]])
            .collect::<Vec<_>>();
        PieceType { id: "r".into(), quantity: 1, area: 30000.0, shape: Shape::Polygon(v) }
    }

    #[test]
    fn distant_source_vertices_remain_distinct_when_imported_as_f32() {
        let offset = 1_000_000_000.0;
        let mut small = [[8., 3.], [32., 3.], [8., 23.]];
        let mut distant = small.map(|[x, y]| [x + offset, y - offset]);
        remove_large_drawing_offset(&mut small);
        assert_eq!(small, [[8., 3.], [32., 3.], [8., 23.]]);
        remove_large_drawing_offset(&mut distant);
        assert_eq!(distant.map(|p| p.map(|x| x as f32)), [[0., 0.], [24., 0.], [0., 20.]]);
    }

    #[test]
    fn signed_area_is_translation_invariant_for_far_origin_and_reversed_winding() {
        let a = 1_000_000_000.0;
        let mut v = [[a, a], [a + 1.0, a], [a + 1.0, a + 1.0], [a, a + 1.0]];
        assert_eq!(polygon_area(&v), 1.0);
        v.reverse();
        assert_eq!(polygon_area(&v), -1.0);
        assert_eq!(polygon_area(&[]), 0.0);
    }

    #[test]
    fn min_rect_undoes_rotation() {
        for deg in [0.0, 17.0, 30.0, 61.0, -44.0] {
            let r = rotated_rect(deg).min_rect_rotation_deg();
            let d = (r + deg).rem_euclid(90.0);
            assert!(d.min(90.0 - d) < 1e-6, "rotation {deg}: got {r}");
        }
    }

    #[test]
    fn touching_or_unsampled_rotation_is_never_declared_impossible() {
        // Exactly fits at -0.031°, between the old grid angles.
        let piece = rotated_rect(0.031);
        assert!(piece.fits_sheet(300.0, 100.0));
        assert!(piece.fits_sheet(100.0, 300.0));
        assert!(!piece.fits_sheet(200.0, 100.0));
        assert!(!piece.fits_sheet(300.0, 99.0));
    }

    #[test]
    fn candidate_angles_dedup() {
        assert_eq!(rotated_rect(0.0).candidate_angles_deg().len(), 4);
        assert_eq!(rotated_rect(30.0).candidate_angles_deg().len(), 8);
    }

    #[test]
    fn hull_of_square_with_inner_point() {
        let h = convex_hull(&[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.5, 0.5], [0.5, 0.0]]);
        assert_eq!(h.len(), 4);
    }
}
