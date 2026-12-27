//! Repeated translations during separation search. Cache only the linear
//! terms of the reference transform, never a previously translated pose.
use super::{Point, Rect, SPolygon};
use crate::geometry::DTransformation;

pub struct RotationCache<'a> {
    reference: &'a SPolygon,
    orientations: [Option<Rotated>; 2],
}

struct Rotated {
    angle: u32,
    reflected: bool,
    // Vertices in destination order followed by the surrogate pole centers.
    points: Vec<Point>,
    bbox: Rect,
    poi: Point,
}

impl<'a> RotationCache<'a> {
    pub fn new(reference: &'a SPolygon) -> Self {
        Self {
            reference,
            orientations: [None, None],
        }
    }

    /// As for transform_from, dst must be a clone of the reference, possibly
    /// transformed by an earlier sample. On a third orientation leave dst
    /// untouched so the caller can fall back to its usual transform.
    #[must_use]
    pub fn try_transform(&mut self, dst: &mut SPolygon, dt: DTransformation) -> bool {
        let angle = dt.rotation().to_bits();
        for slot in &mut self.orientations {
            let pose = slot.get_or_insert_with(|| Rotated::new(self.reference, dt));
            if pose.angle == angle && pose.reflected == dt.reflected {
                pose.translate(self.reference, dst, dt.translation());
                return true;
            }
        }
        false
    }
}

impl Rotated {
    fn new(src: &SPolygon, dt: DTransformation) -> Self {
        let t = dt.compose();
        let [a, b, _] = t.matrix()[0].map(|v| v.into_inner());
        let [d, e, _] = t.matrix()[1].map(|v| v.into_inner());
        // Match point.rs through its second multiply and first addition.
        // Even adding a temporary +0 translation could change a signed zero.
        let rotate = |Point(x, y)| Point(a * x + b * y, d * x + e * y);
        let poles = src
            .surrogate
            .as_ref()
            .map_or(&[][..], |s| s.poles.as_slice());
        let mut points = Vec::with_capacity(src.vertices.len() + poles.len());
        points.extend(src.vertices.iter().copied().map(rotate));
        if dt.reflected {
            points.reverse();
        }
        let bbox = SPolygon::generate_bounding_box(&points);
        points.extend(poles.iter().map(|p| rotate(p.center)));
        Self {
            angle: dt.rotation().to_bits(),
            reflected: dt.reflected,
            points,
            bbox,
            poi: rotate(src.poi.center),
        }
    }

    fn translate(&self, src: &SPolygon, dst: &mut SPolygon, (tx, ty): (f32, f32)) {
        let shift = |Point(x, y)| Point(x + tx, y + ty);
        let n = src.vertices.len();
        let (vertices, poles) = self.points.split_at(n);
        assert_eq!(dst.vertices.len(), n);
        for (p, &q) in dst.vertices.iter_mut().zip(vertices) {
            *p = shift(q);
        }
        dst.poi.center = shift(self.poi);
        if let Some(s) = dst.surrogate.as_mut() {
            debug_assert_eq!(s.poles.len(), poles.len());
            for (p, &center) in s.poles.iter_mut().zip(poles) {
                p.center = shift(center);
            }
            if s.hull_reversed() != (src.surrogate().hull_reversed() ^ self.reflected) {
                s.reverse_vertex_order(n);
            }
        }

        // Rounded addition of the same finite value is monotone, so the
        // extrema translate exactly. Retain the original signed-zero tie rule.
        let b = self.bbox;
        let (x0, y0) = (b.x_min + tx, b.y_min + ty);
        let (x1, y1) = (b.x_max + tx, b.y_max + ty);
        dst.bbox = if x0 == 0. || y0 == 0. || x1 == 0. || y1 == 0. {
            SPolygon::generate_bounding_box(&dst.vertices)
        } else {
            Rect::try_new(x0, y0, x1, y1).unwrap()
        };
    }
}
