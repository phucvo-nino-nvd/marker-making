//! Exact-vertex, fixed-direction horizontal compaction.
//!
//! In each open horizontal slab between consecutive vertex ordinates the
//! interior of a simple polygon is a union of linearly bounded intervals.
//! For two such intervals the forbidden relative translation in x across
//! a common slab is an open interval, with extrema attained at its ends.
//! Choosing one side of every interval gives difference constraints. Their
//! least nonnegative solution minimizes the right wall for *that ordering*.
use super::{Point, Pose, Request};
use anyhow::{Result, ensure};

#[derive(Clone, Copy)]
struct Edge {
    first: Point,
    last: Point,
}

impl Edge {
    fn at(&self, y: f64) -> f64 {
        let ([x0, y0], [x1, y1]) = (self.first, self.last);
        if y <= y0 {
            x0
        } else if y >= y1 {
            x1
        } else {
            x0 + (y - y0) / (y1 - y0) * (x1 - x0)
        }
    }
}

pub(super) struct Slab {
    lo: f64,
    hi: f64,
    spans: Vec<[Edge; 2]>,
}

fn decompose(points: &[Point]) -> Result<Vec<Slab>> {
    let mut levels: Vec<_> = points.iter().map(|p| p[1]).collect();
    levels.sort_unstable_by(f64::total_cmp);
    levels.dedup();
    let mut edges = vec![];
    for (&p, &q) in points.iter().zip(points.iter().cycle().skip(1)) {
        if p[1] != q[1] {
            let (first, last) = if p[1] < q[1] { (p, q) } else { (q, p) };
            edges.push(Edge { first, last });
        }
    }
    let mut slabs = Vec::new();
    for levels in levels.windows(2) {
        let (lo, hi) = (levels[0], levels[1]);
        let mid = (lo + hi) * 0.5;
        let mut active: Vec<_> = edges
            .iter()
            .copied()
            .filter(|e| e.first[1] <= lo && hi <= e.last[1])
            .collect();
        ensure!(active.len().is_multiple_of(2), "open polygon");
        active.sort_unstable_by(|a, b| a.at(mid).total_cmp(&b.at(mid)));
        let spans = active.chunks_exact(2).map(|e| [e[0], e[1]]).collect();
        slabs.push(Slab { lo, hi, spans });
    }
    Ok(slabs)
}

pub struct Shape {
    pub points: Vec<Point>,
    pub w: f64,
    pub h: f64,
    pub area: f64,
    pub(super) slabs: [Vec<Slab>; 2],
}

impl Shape {
    fn new(points: &[Point]) -> Result<Self> {
        ensure!(
            points.len() >= 3 && points.iter().flatten().all(|v| v.is_finite()),
            "bad vertices"
        );
        let lx = points.iter().map(|p| p[0]).fold(f64::INFINITY, f64::min);
        let ly = points.iter().map(|p| p[1]).fold(f64::INFINITY, f64::min);
        let mut points: Vec<_> = points.iter().map(|p| [p[0] - lx, p[1] - ly]).collect();
        let w = points.iter().map(|p| p[0]).fold(0., f64::max);
        let h = points.iter().map(|p| p[1]).fold(0., f64::max);
        let twice: f64 = points
            .iter()
            .zip(points.iter().cycle().skip(1))
            .map(|(p, q)| p[0] * q[1] - p[1] * q[0])
            .sum();
        ensure!(
            w.is_finite() && h.is_finite() && twice.is_finite() && twice != 0.,
            "degenerate polygon"
        );
        if twice < 0. {
            points.reverse();
        }
        let reverse: Vec<_> = points.iter().map(|p| [w - p[0], h - p[1]]).collect();
        let slabs = [decompose(&points)?, decompose(&reverse)?];
        Ok(Self {
            points,
            w,
            h,
            area: twice.abs() * 0.5,
            slabs,
        })
    }
}

// Orient the open interval disjunctions for x_b - x_a around the proposed
// offset dx. For an already feasible input this preserves every local order.
// A slightly overlapping f32 proposal can be repaired if the graph is feasible.
pub(super) fn bounds(a: &[Slab], b: &[Slab], dx: f64, dy: f64, touch: f64) -> (f64, f64) {
    let (mut i, mut j) = (0, 0);
    let (mut lower, mut upper) = (f64::NEG_INFINITY, f64::INFINITY);
    while i < a.len() && j < b.len() {
        let (aa, bb) = (&a[i], &b[j]);
        let lo = aa.lo.max(bb.lo + dy);
        let hi = aa.hi.min(bb.hi + dy);
        if lo + touch < hi {
            for [al, ar] in &aa.spans {
                for [bl, br] in &bb.spans {
                    let left = (al.at(lo) - br.at(lo - dy)).min(al.at(hi) - br.at(hi - dy));
                    let right = (ar.at(lo) - bl.at(lo - dy)).max(ar.at(hi) - bl.at(hi - dy));
                    if dx * 2. < left + right {
                        upper = upper.min(left);
                    } else {
                        lower = lower.max(right);
                    }
                }
            }
        }
        if aa.hi <= bb.hi + dy {
            i += 1;
        } else {
            j += 1;
        }
    }
    (lower, upper)
}

pub struct Layout<'a> {
    pub req: &'a Request,
    pub shapes: Vec<Shape>,
    pub(super) touch: f64,
}

impl<'a> Layout<'a> {
    pub fn new(req: &'a Request) -> Result<Self> {
        ensure!(
            req.width > 0. && req.width.is_finite() && !req.items.is_empty(),
            "missing fabric or items"
        );
        let shapes = req
            .shapes
            .iter()
            .map(|p| Shape::new(p))
            .collect::<Result<Vec<_>>>()?;
        for &(idx, angle) in &req.items {
            ensure!(
                idx < shapes.len() && matches!(angle, -1 | 0 | 180),
                "unknown item or angle"
            );
            ensure!(
                shapes[idx].h <= req.width + 1e-9,
                "piece too tall for the fabric"
            );
        }
        Ok(Self {
            req,
            shapes,
            touch: 1e-10,
        })
    }
    #[inline]
    pub fn shape(&self, i: usize) -> &Shape {
        &self.shapes[self.req.items[i].0]
    }
    pub fn length(&self, p: &[Pose]) -> f64 {
        p.iter()
            .enumerate()
            .map(|(i, pose)| pose.0 + self.shape(i).w)
            .fold(0., f64::max)
    }
    /// First-fit decreasing width of bounding boxes. Valid before import,
    /// including pieces spanning the entire fabric width.
    pub fn shelves(&self) -> Vec<Pose> {
        let mut order: Vec<_> = (0..self.req.items.len()).collect();
        order.sort_unstable_by(|&i, &j| {
            self.shape(j)
                .w
                .total_cmp(&self.shape(i).w)
                .then_with(|| self.shape(j).h.total_cmp(&self.shape(i).h))
        });
        let mut out = vec![(0., 0., 0); order.len()];
        let mut cols = Vec::<(f64, f64)>::new();
        let mut x = 0.;
        for i in order {
            let a = self.shape(i);
            let col = if let Some(col) = cols.iter_mut().find(|c| c.1 + a.h <= self.req.width) {
                col
            } else {
                cols.push((x, 0.));
                x += a.w;
                cols.last_mut().unwrap()
            };
            out[i] = (col.0, col.1, self.req.items[i].1.max(0));
            col.1 += a.h;
        }
        out
    }
    pub fn normalize(&self, p: &mut [Pose]) -> bool {
        if p.len() != self.req.items.len() {
            return false;
        }
        let left = p.iter().map(|v| v.0).fold(f64::INFINITY, f64::min);
        for (i, (x, y, d)) in p.iter_mut().enumerate() {
            let angle = self.req.items[i].1;
            *x -= left;
            if !x.is_finite()
                || !y.is_finite()
                || !matches!(*d, 0 | 180)
                || (angle != -1 && *d != angle)
            {
                return false;
            }
            *y = y.clamp(0., (self.req.width - self.shape(i).h).max(0.));
        }
        true
    }

    pub fn feasible(&self, p: &[Pose]) -> bool {
        if p.len() != self.req.items.len() {
            return false;
        }
        for (i, &(x, y, d)) in p.iter().enumerate() {
            let a = self.shape(i);
            let allowed = self.req.items[i].1;
            if !x.is_finite()
                || !y.is_finite()
                || x < 0.
                || y < 0.
                || y + a.h > self.req.width + 1e-9
                || !matches!(d, 0 | 180)
                || (allowed != -1 && allowed != d)
            {
                return false;
            }
            for (j, &(z, t, r)) in p[..i].iter().enumerate() {
                let b = self.shape(j);
                if x + a.w <= z || z + b.w <= x || y + a.h <= t || t + b.h <= y {
                    continue;
                }
                let (lo, hi) = bounds(
                    &a.slabs[(d == 180) as usize],
                    &b.slabs[(r == 180) as usize],
                    z - x,
                    t - y,
                    self.touch,
                );
                if z - x < lo - 1e-8 || z - x > hi + 1e-8 {
                    return false;
                }
            }
        }
        true
    }

    /// Solve the horizontal difference constraints. Far pairs use a cheap
    /// conservative bounding-box order to avoid processing distant edges.
    pub fn compact(&self, p: &[Pose]) -> Option<Vec<Pose>> {
        let mut edges = vec![Vec::<(usize, f64)>::new(); p.len()];
        let mut order: Vec<_> = (0..p.len()).collect();
        order.sort_unstable_by(|&i, &j| p[i].0.total_cmp(&p[j].0));
        for (k, &i) in order.iter().enumerate() {
            let (x, y, d) = p[i];
            let a = self.shape(i);
            for &j in &order[k + 1..] {
                let (z, t, r) = p[j];
                let b = self.shape(j);
                if y + a.h <= t || t + b.h <= y {
                    continue;
                }
                if x + a.w + 0.05 * (a.w + b.w) < z {
                    edges[i].push((j, a.w));
                    continue;
                }
                let (lo, hi) = bounds(
                    &a.slabs[(d == 180) as usize],
                    &b.slabs[(r == 180) as usize],
                    z - x,
                    t - y,
                    self.touch,
                );
                if lo.is_finite() {
                    edges[i].push((j, lo));
                }
                if hi.is_finite() {
                    edges[j].push((i, -hi));
                }
            }
        }
        let mut out: Vec<_> = p.iter().map(|&(_, y, d)| (0., y, d)).collect();
        for _ in 0..p.len() {
            let mut changed = false;
            for &i in &order {
                for &(j, b) in &edges[i] {
                    let t = out[i].0 + b;
                    if t > out[j].0 + 1e-10 {
                        out[j].0 = t;
                        changed = true;
                    }
                }
            }
            if !changed {
                return Some(out);
            }
        }
        None
    }
}
