//! Rasterize a placed polygon without sealing its open pockets.
//! Between projections of boundary segments the whole column of
//! the slab is either inside or outside. Crossing parity at the
//! centre line classifies each such column, including vertex ties.
use super::{Board, PAD, SPolygon, Span, across};
use jagua_rs::geometry::primitives::Point;

#[derive(Clone, Copy)]
struct Cut {
    span: Span,
    crosses: bool,
}

#[derive(Default)]
pub(super) struct Cells {
    bands: Vec<Vec<Cut>>,
}

fn monotone(points: &[Point]) -> bool {
    let mut signs = 0;
    let mut last = 0;
    let mut y = points.last().map_or(0.0, |p| p.1);
    for p in points {
        let s = if p.1 > y { 1 } else if p.1 < y { -1 } else { 0 };
        if s != 0 && s != last {
            signs += 1;
            if signs > 3 {
                return false;
            }
            last = s;
        }
        y = p.1;
    }
    true
}

fn join(row: &mut Vec<Cut>) -> Option<()> {
    row.sort_unstable_by(|a, b| a.span.l.total_cmp(&b.span.l));
    let mut count = 0;
    let mut inside = false;
    for i in 0..row.len() {
        let cut = row[i];
        if count > 0 && (inside || cut.span.l <= row[count - 1].span.r) {
            let q = &mut row[count - 1].span;
            q.r = q.r.max(cut.span.r);
        } else {
            row[count] = cut;
            count += 1;
        }
        inside ^= cut.crosses;
    }
    row.truncate(count);
    (!inside && count > 0).then_some(())
}

impl Cells {
    fn project(
        &mut self, points: &[Point], origin: [f32; 2], cell: f32, height: usize,
    ) -> Option<std::ops::RangeInclusive<usize>> {
        if height == 0 || !cell.is_finite() || cell <= 0.0 {
            return None;
        }
        let pad = f64::from(PAD);
        let step = f64::from(cell);
        let local = |p: Point| (f64::from(p.0) - f64::from(origin[0]), f64::from(p.1) - f64::from(origin[1]));
        let mut low = height;
        let mut high = 0;
        for &p in points {
            let (_, y) = local(p);
            low = low.min(((y - pad) / step).floor() as usize);
            high = high.max(((y + pad) / step).floor() as usize);
        }
        high = high.min(height - 1);
        if low > high {
            return None;
        }
        if high >= self.bands.len() {
            self.bands.resize_with(high + 1, Vec::new);
        }
        for row in &mut self.bands[low..=high] {
            row.clear();
        }
        let mut prev = local(*points.last()?);
        for &p in points {
            let next = local(p);
            let ((x, y), (u, v)) = if prev.1 <= next.1 { (prev, next) } else { (next, prev) };
            prev = next;
            let from = ((y - pad) / step).floor() as usize;
            let to = (((v + pad) / step).floor() as usize).min(high);
            for j in from..=to {
                let bottom = j as f64 * step;
                let centre = bottom + 0.5 * step;
                let (a, b) = if v > y {
                    let at = |t: f64| x + (u - x) * ((t - y) / (v - y)).clamp(0.0, 1.0);
                    (at(bottom - pad), at(bottom + step + pad))
                } else {
                    (x, u)
                };
                let span = Span { l: (a.min(b) - pad) as f32, r: (a.max(b) + pad) as f32 };
                self.bands[j].push(Cut { span, crosses: y <= centre && centre < v });
            }
        }
        for row in &mut self.bands[low..=high] {
            join(row)?;
        }
        Some(low..=high)
    }

    pub(super) fn mark(&mut self, board: &mut Board, shape: &SPolygon) -> Option<()> {
        let points = shape.vertices();
        let h = board.gap.len();
        if !monotone(points)
            && let Some(rows) = self.project(points, board.origin, board.cell, h)
        {
            for y in rows {
                for cut in &self.bands[y] {
                    board.paint(0.0, y, std::slice::from_ref(&cut.span));
                }
            }
        } else {
            let (y, spans) = across(shape, board.origin, board.cell, h)?;
            board.paint(0.0, y, &spans);
        }
        Some(())
    }
}



// A form has one enclosing section per scan line. Also retain the
// largest opening inside it. Quantize inwards and reject narrow slivers.
impl Cells {
    pub(super) fn openings(
        &mut self, shape: &SPolygon, origin: [f32; 2], cell: f32, height: usize, unit: f32,
    ) -> Option<Vec<[u16; 2]>> {
        let points = shape.vertices();
        if monotone(points) || self.project(points, origin, cell, height)? != (0..=height - 1) {
            return None;
        }
        let mut result = vec![[0; 2]; height];
        let mut any = false;
        for (y, row) in self.bands[..height].iter().enumerate() {
            for cuts in row.windows(2) {
                let a = (cuts[0].span.r * unit).ceil() as u16;
                let b = (cuts[1].span.l * unit).floor() as u16;
                let [l, r] = result[y];
                if b.saturating_sub(a) > (r - l).max(1) {
                    result[y] = [a, b];
                    any = true;
                }
            }
        }
        any.then_some(result)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fork() -> Vec<Point> {
        vec![
            Point(1., 1.), Point(8., 1.), Point(8., 9.), Point(6., 9.),
            Point(6., 3.), Point(3., 3.), Point(3., 9.), Point(1., 9.),
        ]
    }

    #[test]
    fn cavity_stays_open_only_above_its_floor() {
        let mut points = fork();
        let mut s = Cells::default();
        for _ in 0..2 {
            assert!(!monotone(&points));
            assert_eq!(s.project(&points, [0.0; 2], 1., 10), Some(0..=9));
            assert_eq!(s.bands[3].len(), 1);
            assert_eq!(s.bands[4].len(), 2);
            assert!(s.bands[4][0].span.r > 3. && s.bands[4][0].span.r < 3.02);
            assert!(s.bands[4][1].span.l < 6. && s.bands[4][1].span.l > 5.98);
            points.reverse();
        }
    }

    #[test]
    fn at_a_vertex_reversing_or_translating_the_ring_is_safe() {
        let mut points = fork();
        points[4] = Point(4., 5.5);
        points.remove(5);
        let mut s = Cells::default();
        for _ in 0..points.len() {
            assert!(!monotone(&points));
            let before = s.project(&points, [0., 0.], 1., 7);
            assert_eq!(before, Some(0..=6));
            assert_eq!(s.bands[5].len(), 1);
            assert_eq!(s.bands[6].len(), 2);
            assert!(s.project(&points, [0., -20.], 1., 7).is_none());
            points.rotate_left(1);
        }
    }

    #[test]
    fn monotone_polygon_keeps_the_original_single_interval_path() {
        let mut ring = vec![Point(0., 1.), Point(1., 0.), Point(2., 1.), Point(1., 2.)];
        for _ in 0..4 {
            assert!(monotone(&ring));
            ring.rotate_left(1);
        }
    }
}
