//! Outer no-fit profiles. Negation about the box centre represents a half turn.
//! The right-hand envelope of A - B also serves (-B) - (-A).
use std::collections::HashMap;
use std::ops::{Add, Mul, Neg, Sub};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, OnceLock};

pub const INF: f64 = f64::INFINITY;
pub const EPS: f64 = 1e-8;

// Equal keys can reverse the order of two coincident pieces. That changes
// the direction of the separation gradient and subsequent search steps.
// Preserve libstdc++'s median-of-three partition and stable small runs.
pub(crate) fn reference_sort<T, F: Fn(&T, &T) -> bool>(values: &mut [T], less: F) {
    fn sift<T, F: Fn(&T, &T) -> bool>(values: &mut [T], root: usize, less: &F) {
        // Match the depth-limit heap fallback: favor the right child on
        // ties, descend to a leaf, then reinsert the displaced root.
        let mut at = root;
        while at < values.len() / 2 {
            let left = 2 * at + 1;
            let right = left + 1;
            let child = if right == values.len() || less(&values[right], &values[left]) {
                left
            } else {
                right
            };
            values.swap(at, child);
            at = child;
        }
        while at > root {
            let parent = (at - 1) / 2;
            if !less(&values[parent], &values[at]) {
                break;
            }
            values.swap(parent, at);
            at = parent;
        }
    }

    fn partition<T, F: Fn(&T, &T) -> bool>(values: &mut [T], budget: u32, less: &F) {
        let n = values.len();
        if n <= 16 {
            for i in 1..n {
                let mut j = i;
                while j > 0 && less(&values[j], &values[j - 1]) {
                    values.swap(j, j - 1);
                    j -= 1;
                }
            }
            return;
        }
        if budget == 0 {
            for parent in (0..n / 2).rev() {
                sift(values, parent, less);
            }
            for last in (1..n).rev() {
                values.swap(0, last);
                sift(&mut values[..last], 0, less);
            }
            return;
        }
        let (a, b, c) = (1, n / 2, n - 1);
        let (x, y, z) = (&values[a], &values[b], &values[c]);
        let pivot = if less(x, y) {
            if less(y, z) {
                b
            } else if less(x, z) {
                c
            } else {
                a
            }
        } else if less(x, z) {
            a
        } else if less(y, z) {
            c
        } else {
            b
        };
        values.swap(0, pivot);
        let (mut lo, mut hi) = (1, n);
        loop {
            while less(&values[lo], &values[0]) {
                lo += 1;
            }
            hi -= 1;
            while less(&values[0], &values[hi]) {
                hi -= 1;
            }
            if lo >= hi {
                break;
            }
            values.swap(lo, hi);
            lo += 1;
        }
        let (left, right) = values.split_at_mut(lo);
        partition(left, budget - 1, less);
        partition(right, budget - 1, less);
    }
    if values.len() > 1 {
        partition(values, 2 * values.len().ilog2(), &less);
    }
}

#[derive(Clone, Copy, Default, Debug, PartialEq)]
pub struct V {
    pub x: f64,
    pub y: f64,
}

impl V {
    pub const fn new(x: f64, y: f64) -> Self {
        Self { x, y }
    }
    pub fn swapped(self) -> Self {
        Self::new(self.y, self.x)
    }
    pub fn dot(self, v: Self) -> f64 {
        self.x * v.x + self.y * v.y
    }
    pub fn norm2(self) -> f64 {
        self.dot(self)
    }
    pub fn cross(self, v: Self) -> f64 {
        self.x * v.y - self.y * v.x
    }
}
impl Add for V {
    type Output = Self;
    fn add(self, v: Self) -> Self {
        Self::new(self.x + v.x, self.y + v.y)
    }
}
impl Sub for V {
    type Output = Self;
    fn sub(self, v: Self) -> Self {
        Self::new(self.x - v.x, self.y - v.y)
    }
}
impl Mul<f64> for V {
    type Output = Self;
    fn mul(self, t: f64) -> Self {
        Self::new(self.x * t, self.y * t)
    }
}
impl Neg for V {
    type Output = Self;
    fn neg(self) -> Self {
        Self::new(-self.x, -self.y)
    }
}

pub struct Shape {
    pub half: V,
    pub area: f64,
    pub ring: Vec<V>,
    #[cfg(all(feature = "profile-avx2", target_arch = "x86_64"))]
    supports: Vec<simd::Support>,
}

impl Shape {
    fn new(points: &[V], turn: bool, vertical: bool) -> Self {
        assert!(points.len() >= 3, "vertices");
        let (mut lo, mut hi) = (V::new(INF, INF), V::new(-INF, -INF));
        let mut ring = Vec::with_capacity(points.len());
        for &point in points {
            assert!(point.x.is_finite() && point.y.is_finite(), "coordinates");
            let v = if vertical { point.swapped() } else { point };
            lo = V::new(lo.x.min(v.x), lo.y.min(v.y));
            hi = V::new(hi.x.max(v.x), hi.y.max(v.y));
            if ring.last().is_none_or(|&p: &V| (p - v).norm2() > 0.) {
                ring.push(v);
            }
        }
        if (ring[0] - *ring.last().unwrap()).norm2() == 0. {
            ring.pop();
        }
        assert!(ring.len() >= 3, "collapsed");
        let half = (hi - lo) * 0.5;
        for v in &mut ring {
            *v = ((*v - lo) - half) * if turn { -1. } else { 1. };
        }
        let mut area = 0.;
        let mut last = *ring.last().unwrap();
        for &v in &ring {
            area += last.cross(v);
            last = v;
        }
        if area < 0. {
            ring.reverse();
        }
        area = 0.5 * area.abs();
        assert!(area > 0. && area.is_finite(), "area");
        Self {
            half,
            area,
            #[cfg(all(feature = "profile-avx2", target_arch = "x86_64"))]
            supports: simd::prepare(&ring),
            ring,
        }
    }
}

#[derive(Clone, Copy, Debug)]
pub struct Segment {
    pub lo: f64,
    pub hi: f64,
    pub x0: f64,
    pub x1: f64,
    pub slope: f64,
}

impl Segment {
    fn new(lo: f64, hi: f64, x0: f64, x1: f64) -> Self {
        Self {
            lo,
            hi,
            x0,
            x1,
            slope: (x1 - x0) / (hi - lo),
        }
    }
    pub fn x(&self, y: f64) -> f64 {
        self.x0 + (y - self.lo) * self.slope
    }
}

// A right-facing edge of a CCW polygon points upward. On the other polygon
// a supporting vertex must be a local maximum along this edge's normal.
fn candidates(a: &Shape, b: &Shape, lines: &mut Vec<Segment>) {
    #[cfg(all(feature = "profile-avx2", target_arch = "x86_64"))]
    if !b.supports.is_empty() && std::is_x86_feature_detected!("avx2") {
        // SAFETY: checked above, b.supports is built from this immutable ring.
        return unsafe { simd::candidates(a, b, lines) };
    }
    scalar_candidates(a, b, lines);
}

fn scalar_candidates(a: &Shape, b: &Shape, lines: &mut Vec<Segment>) {
    let mut p = *a.ring.last().unwrap();
    for &q in &a.ring {
        if q.y - p.y > 1e-11 {
            let normal = V::new(q.y - p.y, p.x - q.x);
            let mut before = *b.ring.last().unwrap();
            for (k, &v) in b.ring.iter().enumerate() {
                let after = b.ring.get(k + 1).copied().unwrap_or(b.ring[0]);
                if normal.dot(before - v) <= 1e-8 && normal.dot(after - v) <= 1e-8 {
                    lines.push(Segment::new(p.y + v.y, q.y + v.y, p.x + v.x, q.x + v.x));
                }
                before = v;
            }
        }
        p = q;
    }
}

#[cfg(all(feature = "profile-avx2", target_arch = "x86_64"))]
#[path = "simd.rs"]
mod simd;

const BINS: usize = 64;

// The profile cache owns the finished segments. Construction scratch belongs
// to a worker thread and can be reused across thousands of independent pairs.
#[derive(Default)]
struct Scratch {
    lines: Vec<Segment>,
    events: Vec<f64>,
    active: Vec<usize>,
}
thread_local! {
    static SCRATCH: std::cell::RefCell<Scratch> = std::cell::RefCell::default();
}

pub struct Profile {
    pub segments: Vec<Segment>,
    first: [u32; BINS],
    pub half: f64,
    scale: f64,
}

impl Profile {
    fn new(a: &Shape, b: &Shape) -> Self {
        SCRATCH.with_borrow_mut(|scratch| {
            let out = Self::build(a, b, scratch);
            // A single pathological outline must not permanently bloat a web worker.
            if scratch.lines.capacity() > 16_384 {
                *scratch = Scratch::default();
            }
            out
        })
    }

    fn build(a: &Shape, b: &Shape, scratch: &mut Scratch) -> Self {
        let half = a.half.y + b.half.y;
        let scale = BINS as f64 / (2. * half);
        let Scratch {
            lines,
            events,
            active,
        } = scratch;
        lines.clear();
        events.clear();
        active.clear();
        candidates(a, b, lines);
        if !std::ptr::eq(a, b) {
            candidates(b, a, lines);
        }
        reference_sort(lines, |l, r| l.lo < r.lo);
        events.reserve(2 * lines.len() + 2);
        events.extend([-half, half]);
        for line in lines.iter() {
            events.extend([line.lo, line.hi]);
        }
        events.sort_unstable_by(f64::total_cmp);
        let mut segments: Vec<Segment> = Vec::new();
        let mut next = 0;
        let mut last = None;
        for span in events.windows(2) {
            let (mut lo, hi) = (span[0], span[1]);
            if hi - lo <= 1e-10 {
                continue;
            }
            while next < lines.len() && lines[next].lo <= lo {
                active.push(next);
                next += 1;
            }
            active.retain(|&j| lines[j].hi > lo);
            if active.is_empty() {
                // Numerical degeneracy. The enclosing box is conservative.
                let width = a.half.x + b.half.x;
                segments.clear();
                segments.push(Segment::new(-half, half, width, width));
                break;
            }
            // Follow the upper envelope, switching to steeper lines at their
            // intersections. Joining runs keeps the original slope intact.
            let mut k = active[0];
            for &j in active.iter() {
                let gain = lines[j].x(lo) - lines[k].x(lo);
                if gain > 1e-10 || (gain >= -1e-10 && lines[j].slope > lines[k].slope) {
                    k = j;
                }
            }
            while lo < hi {
                let winner = &lines[k];
                let mut to = hi;
                let mut change = None;
                for &j in active.iter() {
                    let other = &lines[j];
                    if other.slope <= winner.slope || other.x(to) <= winner.x(to) + 1e-11 {
                        continue;
                    }
                    let t = (winner.x(lo) - other.x(lo)) / (other.slope - winner.slope);
                    to = (lo + t).clamp(lo, to);
                    change = Some(j);
                }
                if to > lo {
                    if last == Some(k) {
                        let tail = segments.last_mut().unwrap();
                        tail.hi = to;
                        tail.x1 = winner.x(to);
                    } else {
                        segments.push(Segment {
                            lo,
                            hi: to,
                            x0: winner.x(lo),
                            x1: winner.x(to),
                            slope: winner.slope,
                        });
                        last = Some(k);
                    }
                }
                let Some(j) = change else {
                    break;
                };
                lo = to;
                k = j;
            }
        }
        assert!(!segments.is_empty(), "narrow profile");
        let mut first = [0; BINS];
        let mut j = 0;
        for (i, cell) in first.iter_mut().enumerate() {
            let y = i as f64 / scale - half;
            while j + 1 < segments.len() && segments[j].hi < y {
                j += 1;
            }
            *cell = j as u32;
        }
        Self {
            segments,
            first,
            half,
            scale,
        }
    }

    #[inline]
    pub fn index(&self, y: f64) -> usize {
        let cell = (((y + self.half) * self.scale) as usize).min(BINS - 1);
        let mut i = self.first[cell] as usize;
        while i + 1 < self.segments.len() && self.segments[i].hi <= y {
            i += 1;
        }
        i
    }
    #[inline]
    pub fn x(&self, y: f64) -> f64 {
        self.segments[self.index(y)].x(y)
    }
}

#[derive(Clone)]
pub struct Band {
    pub right: Arc<Profile>,
    pub left: Arc<Profile>,
}

impl Band {
    #[inline]
    pub fn hi(&self, y: f64) -> f64 {
        self.right.x(y)
    }
    #[inline]
    pub fn lo(&self, y: f64) -> f64 {
        -self.left.x(-y)
    }
}

// Cache each unordered Minkowski sum only once. For small catalogues,
// triangular indexing avoids hashing and locks on the hot lookup path.
// Large catalogues allocate memory only for the profiles actually used.
type Dense = Box<[OnceLock<Arc<Profile>>]>;
type Sparse = HashMap<(usize, usize, bool), Arc<Profile>>;

pub struct Tables {
    pub w: f64,
    pub shapes: [Vec<Shape>; 2],
    dense: [OnceLock<Dense>; 2],
    sparse: Mutex<Sparse>,
    count: AtomicUsize,
}

impl Tables {
    pub fn new(width: f64) -> Self {
        assert!(width > 0. && width.is_finite(), "strip width");
        Self {
            w: width,
            shapes: Default::default(),
            dense: Default::default(),
            sparse: Mutex::default(),
            count: AtomicUsize::new(0),
        }
    }
    pub fn add(&mut self, points: &[V]) {
        let variants = [false, true]
            .map(|vertical| [false, true].map(|turn| Shape::new(points, turn, vertical)));
        if self.dense.iter().any(|grid| grid.get().is_some()) {
            self.dense = Default::default();
            *self.count.get_mut() = 0;
        }
        for (axis, pair) in self.shapes.iter_mut().zip(variants) {
            axis.extend(pair);
        }
    }

    pub fn cache_len(&self) -> usize {
        self.count.load(Ordering::Relaxed)
    }

    #[inline]
    fn profile(&self, i: usize, j: usize, vertical: bool) -> Arc<Profile> {
        let (a, b) = (i.min(j), i.max(j));
        let shapes = &self.shapes[vertical as usize];
        let n = shapes.len();
        let create = || {
            let profile = Arc::new(Profile::new(&shapes[a], &shapes[b]));
            self.count.fetch_add(1, Ordering::Relaxed);
            profile
        };
        if n <= 512 {
            let grid = self.dense[vertical as usize]
                .get_or_init(|| (0..(n * (n + 1) / 2)).map(|_| OnceLock::new()).collect());
            grid[b * (b + 1) / 2 + a].get_or_init(create).clone()
        } else {
            let mut cache = self.sparse.lock().unwrap_or_else(|e| e.into_inner());
            cache.entry((a, b, vertical)).or_insert_with(create).clone()
        }
    }

    #[inline]
    pub fn get(&self, i: usize, j: usize, vertical: bool) -> Band {
        let right = self.profile(i, j ^ 1, vertical);
        let left = if i == j {
            right.clone()
        } else {
            self.profile(j, i ^ 1, vertical)
        };
        Band { right, left }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn half_turns_share_profiles_and_axes_are_distinct() {
        let mut t = Tables::new(10.);
        let triangle = [
            V::new(1., 2.),
            V::new(1., 4.),
            V::new(5., 2.),
            V::new(5., 2.),
            V::new(1., 2.),
        ];
        t.add(&triangle);
        let shape = &t.shapes[0][0];
        assert_eq!(shape.area, 4.);
        assert_eq!(shape.half, V::new(2., 1.));
        assert_eq!(shape.ring.len(), 3);
        let band = t.get(0, 1, false);
        assert_eq!(band.hi(0.), 0.);
        assert_eq!(band.lo(0.), -4.);
        assert_eq!(band.hi(-1.), 2.);
        assert!(Arc::ptr_eq(&band.right, &t.get(1, 0, false).left));
        assert_eq!(t.cache_len(), 2);
        assert_eq!(t.get(0, 1, true).lo(0.), -2.);
        assert_eq!(t.cache_len(), 4);
        t.add(&triangle);
        let second = t.get(2, 1, false);
        assert!(Arc::ptr_eq(&second.right, &t.get(0, 3, false).right));
        assert_eq!(second.hi(-1.), band.hi(-1.));
    }

    #[test]
    fn sparse_cache_handles_large_catalogues() {
        let mut t = Tables::new(3.);
        for _ in 0..257 {
            t.add(&[V::new(0., 0.), V::new(2., 0.), V::new(0., 1.)]);
        }
        let f = t.get(512, 512, false);
        assert_eq!(f.hi(0.), 2.);
        assert!(Arc::ptr_eq(&f.left, &t.get(513, 513, false).right));
        assert_eq!(t.cache_len(), 1);
    }

    #[test]
    #[should_panic(expected = "area")]
    fn rejects_collinear_ring() {
        Tables::new(1.).add(&[V::new(0., 0.), V::new(1., 1.), V::new(2., 2.)]);
    }
}
