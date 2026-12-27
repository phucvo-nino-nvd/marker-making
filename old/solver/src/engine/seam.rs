//! Choose a cut between pieces by minimizing their predicted overlap.
//! A source-side piece stays fixed. A sink-side piece shifts left by
//! the whole cut. Capacities approximate the area that the separator
//! must repair, sampled on horizontal slices of the collision polygons.
use jagua_rs::geometry::DTransformation;
use jagua_rs::probs::spp::entities::{SPPlacement, SPProblem};
use std::time::Instant;

#[derive(Clone, Copy)]
struct Edge {
    end: usize,
    reverse: usize,
    capacity: f64,
}

struct Flow {
    edges: Vec<Vec<Edge>>,
    depth: Vec<usize>,
    cursor: Vec<usize>,
}

impl Flow {
    fn new(n: usize) -> Self {
        Self { edges: vec![Vec::new(); n], depth: vec![0; n], cursor: vec![0; n] }
    }

    fn add(&mut self, from: usize, to: usize, capacity: f64) {
        let (a, b) = (self.edges[from].len(), self.edges[to].len());
        self.edges[from].push(Edge { end: to, reverse: b, capacity });
        self.edges[to].push(Edge { end: from, reverse: a, capacity: 0.0 });
    }

    fn augment(&mut self, u: usize, sink: usize, budget: f64) -> f64 {
        if u == sink { return budget; }
        while self.cursor[u] < self.edges[u].len() {
            let i = self.cursor[u];
            let edge = self.edges[u][i];
            if edge.capacity > 1e-8 && self.depth[edge.end] == self.depth[u] + 1 {
                let sent = self.augment(edge.end, sink, budget.min(edge.capacity));
                if sent > 1e-8 {
                    self.edges[u][i].capacity -= sent;
                    self.edges[edge.end][edge.reverse].capacity += sent;
                    return sent;
                }
            }
            self.cursor[u] += 1;
        }
        0.0
    }

    fn cut(&mut self, source: usize, sink: usize, deadline: Instant) -> Option<Vec<bool>> {
        let mut queue = Vec::with_capacity(self.edges.len());
        loop {
            if Instant::now() >= deadline { return None; }
            self.depth.fill(usize::MAX);
            self.depth[source] = 0;
            queue.clear();
            queue.push(source);
            let mut at = 0;
            while at < queue.len() {
                let u = queue[at];
                at += 1;
                for edge in &self.edges[u] {
                    if edge.capacity > 1e-8 && self.depth[edge.end] == usize::MAX {
                        self.depth[edge.end] = self.depth[u] + 1;
                        queue.push(edge.end);
                    }
                }
            }
            if self.depth[sink] == usize::MAX {
                return Some(self.depth.iter().map(|&d| d == usize::MAX).collect());
            }
            self.cursor.fill(0);
            while self.augment(source, sink, f64::INFINITY) > 1e-8 {}
        }
    }
}

#[derive(Clone, Copy)]
struct Span {
    item: usize,
    lo: f32,
    hi: f32,
}

fn overlap(left: Span, right: Span, delta: f32) -> f64 {
    (left.hi.min(right.hi - delta) - left.lo.max(right.lo - delta)).max(0.0) as f64
}

pub(super) enum Shift {
    Applied,
    Fallback,
    Reduce,
}

/// Reposition a subset before the caller resizes the strip, which
/// rebuilds the exact tracker and both workers. No mutation on failure.
pub(super) fn shift(
    prob: &mut SPProblem, split: f32, delta: f32, deadline: Instant, can_reduce: bool,
) -> Shift {
    let pieces = prob.layout().placed_items();
    let n = pieces.len();
    let frame = prob.layout().container().outer_cd().bbox();
    let dy = 3.0;
    let count = (frame.height() / dy).ceil() as usize;
    if !(2..=1600).contains(&n) || !(2..=1600).contains(&count)
        || delta <= 0.0 || delta > frame.width() * 0.10
    {
        return Shift::Fallback;
    }
    let (source, sink) = (n, n + 1);
    let mut graph = Flow::new(n + 2);
    let mut slices = vec![Vec::new(); count];
    let mut hits = Vec::new();
    let mut keys = Vec::with_capacity(n);
    let mut mobile = Vec::with_capacity(n);
    for (i, (key, pi)) in pieces.iter().enumerate() {
        if Instant::now() >= deadline { return Shift::Fallback; }
        keys.push(key);
        let shape = pi.shape();
        mobile.push(shape.area() < 7000.0);
        let bb = shape.bbox();
        let fixed = bb.x_min < frame.x_min + delta + 0.01;
        let moving = bb.x_max > frame.x_max - delta - 0.01;
        if fixed && moving { return Shift::Fallback; }
        // Only use the requested split to break near ties.
        let static_side = fixed || (!moving && shape.centroid().0 <= split);
        let cost = if fixed || moving { 1e12 } else { 0.01 };
        if static_side { graph.add(source, i, cost); } else { graph.add(i, sink, cost); }

        let first = ((bb.y_min - frame.y_min) / dy) as usize;
        let last = ((bb.y_max - frame.y_min) / dy) as usize;
        let points = shape.vertices();
        for (row, spans) in slices.iter_mut().enumerate().take(last + 1).skip(first) {
            let y = frame.y_min + (row as f32 + 0.5) * dy;
            hits.clear();
            let mut a = points[points.len() - 1];
            for &b in points {
                if (a.1 > y) != (b.1 > y) {
                    hits.push(a.0 + (b.0 - a.0) * (y - a.1) / (b.1 - a.1));
                }
                a = b;
            }
            hits.sort_unstable_by(f32::total_cmp);
            for pair in hits.chunks_exact(2) {
                spans.push(Span { item: i, lo: pair[0], hi: pair[1] });
            }
        }
    }
    let mut costs = vec![Vec::<(usize, f64)>::new(); n];
    for spans in &mut slices {
        if Instant::now() >= deadline { return Shift::Fallback; }
        spans.sort_unstable_by(|a, b| a.lo.total_cmp(&b.lo));
        for (i, &a) in spans.iter().enumerate() {
            for &b in &spans[i + 1..] {
                if b.lo >= a.hi + delta { break; }
                if a.item == b.item { continue; }
                let area = overlap(a, b, delta) * dy as f64;
                if area > 0.0 {
                    let row = &mut costs[a.item];
                    if let Some((_, weight)) = row.iter_mut().find(|(j, _)| *j == b.item) {
                        *weight += area;
                    } else {
                        row.push((b.item, area));
                    }
                }
            }
        }
    }
    for (i, row) in costs.iter().enumerate() {
        for &(j, area) in row {
            graph.add(i, j, area);
        }
    }
    let Some(moving) = graph.cut(source, sink, deadline) else { return Shift::Fallback };
    // Estimate how much of the removed area overlaps other pieces
    // before the separator starts repairing this particular cut.
    let mut overlap_area = 0.0;
    let mut fixed_area = 0.0;
    for (i, row) in costs.iter().enumerate() {
        if !moving[i] {
            for &(j, area) in row {
                if moving[j] {
                    overlap_area += area;
                    if !mobile[i] && !mobile[j] { fixed_area += area; }
                }
            }
        }
    }
    let ratio = overlap_area / (delta * frame.height()) as f64;
    // A heavily blocked cut can cost an entire separator window.
    // Decline it before changing the layout so we can try half a step.
    // Contacts involving a small piece can be relieved by relocating
    // it. Count only conflicts between two larger panels here.
    let hard = fixed_area / (delta * frame.height()) as f64;
    if can_reduce && hard > 0.12 {
        log::info!("[CUT] reducing {delta:.2}, overlap fraction {ratio:.4}, heavy {hard:.4}");
        return Shift::Reduce;
    }
    let mut changed = 0;
    for (key, &shift) in keys.into_iter().zip(&moving) {
        if !shift { continue; }
        let item = prob.remove_item(key);
        let (x, y) = item.d_transf.translation();
        let dt = DTransformation::new(item.d_transf.rotation(), (x - delta, y));
        prob.place_item(SPPlacement { item_idx: item.item_idx, d_transf: dt });
        changed += 1;
    }
    log::info!("[CUT] shifted {changed}/{n} by {delta:.2}, overlap fraction {ratio:.4}, heavy {hard:.4}");
    Shift::Applied
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cut_separates_weak_interleaved_connections() {
        let mut graph = Flow::new(6);
        // The two outer pieces are pinned to opposite walls.
        for (a, b, c) in [(4, 0, 500.), (3, 5, 500.), (0, 2, 60.), (0, 1, 3.),
            (1, 3, 29.), (2, 3, 2.), (2, 1, 1.)]
        {
            graph.add(a, b, c);
        }
        let side = graph.cut(4, 5, Instant::now() + std::time::Duration::from_secs(1)).unwrap();
        assert_eq!(&side[..4], &[false, true, false, true]);
    }

    #[test]
    fn overlap_clips_both_ends() {
        let a = Span { item: 0, lo: 2., hi: 9. };
        let b = Span { item: 1, lo: 12., hi: 14. };
        assert_eq!(overlap(a, b, 3.), 0.);
        assert_eq!(overlap(a, b, 4.), 1.);
        assert_eq!(overlap(a, b, 9.), 2.);
        assert_eq!(overlap(a, b, 11.), 1.);
    }
}
