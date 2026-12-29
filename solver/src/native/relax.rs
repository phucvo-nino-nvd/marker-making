//! Axis compression and continuous overlap minimization. Every proposed
//! solution still goes through the separate feasibility check.
use crate::place::{Layout, Placed, Search};
use crate::profile::{Band, Profile, EPS, INF, V};
use std::collections::VecDeque;

pub struct Projection {
    pub d: V,
    pub best: f64,
}

impl Default for Projection {
    fn default() -> Self {
        Self {
            d: V::default(),
            best: INF,
        }
    }
}

impl Projection {
    fn update(&mut self, z: V) {
        let q = z.norm2();
        if q < self.best {
            self.best = q;
            self.d = z;
        }
    }

    fn edge(&mut self, z: V, along: V, sign: f64) {
        let q = along.norm2();
        let r = if q > 0. {
            (z.dot(along) / q).clamp(0., 1.)
        } else {
            0.
        };
        self.update((z - along * r) * sign);
    }

    fn segment(&mut self, p: &Profile, r: V, i: usize, sign: f64) {
        let s = p.segments[i];
        self.edge(
            r - V::new(s.x0, s.lo),
            V::new(s.x1 - s.x0, s.hi - s.lo),
            sign,
        );
        // Across a horizontal ledge at a notch, x(y) can jump.
        if i > 0 {
            let prev = p.segments[i - 1].x1;
            if (s.x0 - prev).abs() > EPS {
                let x = r.x.clamp(s.x0.min(prev), s.x0.max(prev));
                self.update(V::new(r.x - x, r.y - s.lo) * sign);
            }
        }
    }

    fn side(&mut self, p: &Profile, r: V, k: usize, sign: f64) {
        self.segment(p, r, k, sign);
        for i in k + 1..p.segments.len() {
            let dy = p.segments[i].lo - r.y;
            if dy * dy >= self.best {
                break;
            }
            self.segment(p, r, i, sign);
        }
        for i in (0..k).rev() {
            let dy = r.y - p.segments[i].hi;
            if dy * dy >= self.best {
                break;
            }
            self.segment(p, r, i, sign);
        }
    }

    fn cap(&mut self, x0: f64, x1: f64, r: V) {
        if r.y * r.y >= self.best {
            return;
        }
        self.update(V::new(r.x - r.x.clamp(x0.min(x1), x0.max(x1)), r.y));
    }

    /// Callers have already tested the bounding boxes. A point strictly
    /// inside the band is projected onto its closest boundary.
    pub fn inside(&mut self, band: &Band, p: V) -> bool {
        let (l, r) = (&band.left, &band.right);
        let ir = r.index(p.y);
        if p.x >= r.segments[ir].x(p.y) {
            return false;
        }
        let il = l.index(-p.y);
        if -p.x >= l.segments[il].x(-p.y) {
            return false;
        }
        self.cap(
            -l.segments.last().unwrap().x1,
            r.segments[0].x0,
            V::new(p.x, p.y + r.half),
        );
        self.cap(
            -l.segments[0].x0,
            r.segments.last().unwrap().x1,
            V::new(p.x, p.y - r.half),
        );
        if p.x >= 0. {
            self.side(r, p, ir, 1.);
            self.side(l, -p, il, -1.);
        } else {
            self.side(l, -p, il, -1.);
            self.side(r, p, ir, 1.);
        }
        true
    }
}

// At a fixed transverse offset each forbidden interval supplies one
// difference constraint. Apply the closure only if all constraints hold.
pub fn compress_axis(s: &mut Search, a: &mut [Placed], vertical: bool, reverse: bool) -> bool {
    let n = s.n;
    let limit = if vertical { s.w } else { Search::length(a) };
    let mut coords = Vec::with_capacity(n);
    let mut trial = Vec::with_capacity(n);
    for (b, spec) in a.iter().zip(&s.spec) {
        let (mut p, h) = if vertical {
            (b.p.swapped(), b.half.swapped())
        } else {
            (b.p, b.half)
        };
        if reverse {
            p.x = limit - p.x;
        }
        trial.push(if spec.locked { p.x } else { h.x });
        coords.push((p, h));
    }
    let mut order: Vec<_> = (0..n).collect();
    crate::profile::reference_sort(&mut order, |&i, &j| coords[i].0.x < coords[j].0.x);
    let mut edges = Vec::with_capacity(4 * n);
    for (u, &i) in order.iter().enumerate() {
        let (p, h) = coords[i];
        for &j in &order[u + 1..] {
            let (q, v) = coords[j];
            let d = q - p;
            if d.y.abs() >= h.y + v.y - EPS || (s.spec[i].locked && s.spec[j].locked) {
                continue;
            }
            let f = s.table.get(a[i].id, a[j].id, vertical);
            let (lo, hi) = if reverse {
                (-f.hi(d.y), -f.lo(d.y))
            } else {
                (f.lo(d.y), f.hi(d.y))
            };
            if hi - d.x <= d.x - lo {
                edges.push((i, j, hi));
            } else {
                edges.push((j, i, -lo));
            }
        }
    }
    for _ in 0..n {
        let mut changed = false;
        for &(i, j, d) in &edges {
            let to = trial[i] + d;
            if to <= trial[j] + 1e-9 {
                continue;
            }
            if s.spec[j].locked || (vertical && to + coords[j].1.x > s.w + EPS) {
                return false;
            }
            trial[j] = to;
            changed = true;
        }
        if !changed {
            for (b, x) in a.iter_mut().zip(trial) {
                let val = if reverse { limit - x } else { x };
                if vertical {
                    b.p.y = val;
                } else {
                    b.p.x = val;
                }
            }
            return true;
        }
    }
    false
}

fn inner(a: &[V], b: &[V]) -> f64 {
    a.iter().zip(b).fold(0., |acc, (&u, &v)| acc + u.dot(v))
}

fn add(a: &mut [V], b: &[V], w: f64) {
    for (u, &v) in a.iter_mut().zip(b) {
        *u = *u + v * w;
    }
}

struct Near {
    i: usize,
    j: usize,
    band: Band,
    half: V,
}

// The inflation applies only to the numerical optimizer. Exact contacts
// are valid in the output.
const FACTOR: f64 = 1.000015;

struct Neighbors {
    skin: f64,
    reference: Vec<V>,
    order: Vec<usize>,
    near: Vec<Near>,
}

impl Neighbors {
    fn new(s: &Search) -> Self {
        Self {
            skin: (0.012 * s.w).max(0.01),
            reference: Vec::new(),
            order: (0..s.n).collect(),
            near: Vec::with_capacity(5 * s.n),
        }
    }

    fn refresh(&mut self, s: &Search, a: &[Placed], x: &[V]) {
        if !self.reference.is_empty()
            && !x
                .iter()
                .zip(&self.reference)
                .any(|(&p, &r)| (p - r).norm2() > self.skin * self.skin * 0.249)
        {
            return;
        }
        self.reference.clear();
        self.reference.extend_from_slice(x);
        self.near.clear();
        let key = |i: usize| x[i].x - FACTOR * a[i].half.x;
        crate::profile::reference_sort(&mut self.order, |&i, &j| key(i) < key(j));
        for (u, &i) in self.order.iter().enumerate() {
            for &j in &self.order[u + 1..] {
                let half = (a[i].half + a[j].half) * FACTOR;
                if x[j].x - x[i].x > half.x + self.skin {
                    break;
                }
                if (x[j].y - x[i].y).abs() > half.y + self.skin
                    || (s.spec[i].locked && s.spec[j].locked)
                {
                    continue;
                }
                self.near.push(Near {
                    i,
                    j,
                    band: s.table.get(a[i].id, a[j].id, false),
                    half,
                });
            }
        }
    }
}

struct Step {
    dx: Vec<V>,
    dg: Vec<V>,
    scale: f64,
    alpha: f64,
}

pub struct Energy<'a> {
    pub l: f64,
    pub pressure: f64,
    pub lower: f64,
    pub weights: Option<&'a [f64]>,
    front: Vec<f64>,
}

impl Energy<'_> {
    pub fn new(target: f64) -> Self {
        Self {
            l: target,
            pressure: 0.,
            lower: 0.,
            weights: None,
            front: Vec::new(),
        }
    }

    // Analytically minimize pressure * length + squared excesses beyond
    // the moving wall. Several pieces can share the leading edge.
    fn moving_edge(&mut self, a: &[Placed], x: &[V]) -> f64 {
        let ends = x.iter().zip(a).map(|(p, b)| p.x + b.half.x);
        let hi = ends.clone().fold(self.lower, f64::max);
        let mut limit = hi - 0.5 * self.pressure;
        if limit < self.lower && hi <= self.lower {
            return self.lower;
        }
        self.front.clear();
        self.front.extend(ends.filter(|&e| e > limit));
        self.front.sort_unstable_by(|l, r| r.total_cmp(l));
        let mut total = -0.5 * self.pressure;
        for (i, &v) in self.front.iter().enumerate() {
            if i > 0 && v <= limit {
                break;
            }
            total += v;
            limit = total / (i + 1) as f64;
        }
        limit.max(self.lower)
    }

    fn evaluate(
        &mut self,
        s: &mut Search,
        a: &[Placed],
        neighbors: &mut Neighbors,
        x: &[V],
        g: &mut [V],
    ) -> f64 {
        s.evals += 1;
        let mut sum = 0.;
        if self.pressure > 0. {
            self.l = self.moving_edge(a, x);
            sum = 2. * self.pressure * (self.l - self.lower);
        }
        neighbors.refresh(s, a, x);
        let n = s.n;
        for i in 0..n {
            let (p, h) = (x[i], a[i].half);
            let t = V::new(
                (p.x - h.x).min(0.) + (p.x + h.x - self.l).max(0.),
                (p.y - h.y).min(0.) + (p.y + h.y - s.w).max(0.),
            );
            let mult = self.weights.map_or(2., |w| 2. * w[i * n + i]);
            g[i] = t * mult;
            sum += mult * t.norm2();
        }
        for k in &neighbors.near {
            let d = x[k.j] - x[k.i];
            if d.x.abs() >= k.half.x || d.y.abs() >= k.half.y {
                continue;
            }
            let mut proj = Projection::default();
            if proj.inside(&k.band, d * (1. / FACTOR)) {
                let diff = proj.d * FACTOR;
                let mult = self.weights.map_or(1., |w| w[k.i * n + k.j]);
                sum += diff.norm2() * mult;
                let weighted = diff * mult;
                g[k.i] = g[k.i] - weighted;
                g[k.j] = g[k.j] + weighted;
            }
        }
        for (v, spec) in g.iter_mut().zip(&s.spec) {
            if spec.locked {
                *v = V::default();
            }
        }
        0.5 * sum
    }

    /// Limited-memory BFGS with a backtracking line search.
    pub fn solve(&mut self, s: &mut Search, a: &mut [Placed], iterations: i32) -> f64 {
        let n = s.n;
        let mut neighbors = Neighbors::new(s);
        let mut x: Vec<V> = a.iter().map(|b| b.p).collect();
        let mut g = vec![V::default(); n];
        let mut d = g.clone();
        let mut tx = g.clone();
        let mut tg = g.clone();
        let mut loss = self.evaluate(s, a, &mut neighbors, &x, &mut g);
        let mut step = 0.25;
        let mut flat = 0;
        let mut history: VecDeque<Step> = VecDeque::with_capacity(8);
        for iter in 0..iterations {
            if loss <= 1e-12 || loss.is_nan() || (iter % 8 == 0 && s.expired()) {
                break;
            }
            d.copy_from_slice(&g);
            for h in history.iter_mut().rev() {
                h.alpha = h.scale * inner(&d, &h.dx);
                add(&mut d, &h.dg, -h.alpha);
            }
            for p in &mut d {
                *p = *p * step;
            }
            for h in &history {
                let w = h.alpha - h.scale * inner(&d, &h.dg);
                add(&mut d, &h.dx, w);
            }
            let descent = inner(&d, &g);
            if descent <= 1e-15 || descent.is_nan() {
                break;
            }
            let mut next = loss;
            let mut k = 1.;
            for _ in 0..15 {
                tx.copy_from_slice(&x);
                add(&mut tx, &d, -k);
                next = self.evaluate(s, a, &mut neighbors, &tx, &mut tg);
                if next <= loss - 0.0001 * k * descent {
                    break;
                }
                k *= 0.5;
            }
            if next >= loss || next.is_nan() {
                break;
            }
            let mut h = if history.len() == 8 {
                history.pop_front().unwrap()
            } else {
                Step {
                    dx: vec![V::default(); n],
                    dg: vec![V::default(); n],
                    scale: 0.,
                    alpha: 0.,
                }
            };
            for i in 0..n {
                h.dx[i] = tx[i] - x[i];
                h.dg[i] = tg[i] - g[i];
            }
            let curvature = inner(&h.dx, &h.dg);
            if curvature > 1e-13 {
                h.scale = 1. / curvature;
                step = (curvature / inner(&h.dg, &h.dg)).clamp(0.001, 4.);
                history.push_back(h);
            }
            std::mem::swap(&mut tx, &mut x);
            std::mem::swap(&mut tg, &mut g);
            if next > loss * (1. - 1e-8) {
                flat += 1;
            } else {
                flat = 0;
            }
            loss = next;
            if flat >= 5 {
                break;
            }
        }
        for ((b, p), spec) in a.iter_mut().zip(x).zip(&s.spec) {
            if !spec.locked {
                let h = b.half;
                b.p = V::new(h.x.max(p.x), h.y.max(p.y.min(s.w - h.y)));
            }
        }
        loss
    }
}

pub fn lower_bound(s: &Search, a: &[Placed]) -> f64 {
    let mut lower: f64 = 0.;
    let mut area = 0.;
    for (b, spec) in a.iter().zip(&s.spec) {
        area += s.table.shapes[0][b.id].area;
        lower = lower.max(if spec.locked { b.end() } else { 2. * b.half.x });
    }
    lower.max(area / s.w)
}

// Repair a potentially infeasible layout. Permit length growth where it
// costs less than moving the obstructing pieces, then reduce pressure.
pub fn reconcile(s: &mut Search, mut a: Layout, passes: i32) -> Layout {
    let lower = lower_bound(s, &a);
    let mut best = INF;
    let mut saved = Layout::new();
    let mut record = |s: &mut Search, b: &Layout| {
        let len = Search::length(b);
        if len + 1e-8 < best && s.feasible(b, EPS) {
            best = len;
            saved.clone_from(b);
        }
    };
    record(s, &a);
    let mut force = s.w * (0.002 + 0.005 * s.random());
    let stages = passes.clamp(3, 8);
    let ratio = 0.00004f64.powf(1. / (stages - 1) as f64);
    for i in 0..stages {
        if s.expired() {
            break;
        }
        let mut f = Energy::new(Search::length(&a));
        f.lower = lower;
        f.pressure = force;
        f.solve(s, &mut a, if i == 0 { 140 } else { 90 });
        if i + 1 >= stages {
            record(s, &a);
        }
        let mut b = a.clone();
        if compress_axis(s, &mut b, false, false) {
            record(s, &b);
        }
        force *= ratio;
    }
    saved
}

pub fn polish(s: &mut Search, mut a: Layout, passes: i32) -> Layout {
    let lower = lower_bound(s, &a);
    let start = Search::length(&a);
    let valid = s.feasible(&a, EPS);
    let mut best = if valid { start } else { INF };
    let mut saved = if valid { a.clone() } else { Layout::new() };
    if compress_axis(s, &mut a, false, false) && Search::length(&a) < best && s.feasible(&a, EPS) {
        best = Search::length(&a);
        saved.clone_from(&a);
    }
    if !saved.is_empty() {
        a.clone_from(&saved);
    }
    let mut width = Search::length(&a);
    let mut gap = 0.035 * width;
    for pass in 0..passes {
        if s.expired() || width <= lower + EPS {
            break;
        }
        let target = lower.max(width - gap);
        let mut b = a.clone();
        let center = s.random() * width;
        for (piece, spec) in b.iter_mut().zip(&s.spec) {
            if !spec.locked {
                let p = &mut piece.p;
                if pass % 3 == 2 {
                    p.x -= (p.x - center).clamp(0., width - target);
                } else {
                    p.x = piece.half.x.max(p.x * (target / width));
                }
            }
        }
        Energy::new(target).solve(s, &mut b, 110);
        let ok = compress_axis(s, &mut b, false, false);
        let len = Search::length(&b);
        if ok && len < best - 1e-7 && s.feasible(&b, EPS) {
            let gain = width - len;
            best = len;
            width = len;
            a = b;
            saved.clone_from(&a);
            gap = (width * 0.045).min((gap * 0.65).max(1.4 * gain));
        } else {
            gap *= 0.5;
        }
        if gap < 1e-6 * s.w {
            break;
        }
    }
    saved
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::profile::Tables;

    fn squares() -> Tables {
        let mut t = Tables::new(5.);
        t.add(&[
            V::new(0., 0.),
            V::new(2., 0.),
            V::new(2., 2.),
            V::new(0., 2.),
        ]);
        t
    }

    #[test]
    fn projection_distinguishes_edges_caps_and_contact() {
        let t = squares();
        let band = t.get(0, 0, false);
        for (p, d) in [
            (V::new(1.5, 0.), V::new(-0.5, 0.)),
            (V::new(0., -1.5), V::new(0., 0.5)),
        ] {
            let mut proj = Projection::default();
            assert!(proj.inside(&band, p));
            assert_eq!(proj.d, d);
            assert_eq!(proj.best, 0.25);
        }
        assert!(!Projection::default().inside(&band, V::new(2., 0.)));
    }

    #[test]
    fn horizontal_notch_is_a_projection_candidate() {
        let mut t = Tables::new(5.);
        t.add(&[
            V::new(0., 0.),
            V::new(4., 0.),
            V::new(4., 1.),
            V::new(1., 1.),
            V::new(1., 4.),
            V::new(0., 4.),
        ]);
        t.add(&[
            V::new(0., 0.),
            V::new(1., 0.),
            V::new(1., 1.),
            V::new(0., 1.),
        ]);
        let band = t.get(0, 2, false);
        assert_eq!(band.hi(-0.5 - EPS), 2.5);
        assert_eq!(band.hi(-0.5), -0.5);
        let mut proj = Projection::default();
        assert!(proj.inside(&band, V::new(1., -0.625)));
        assert_eq!(proj.d, V::new(0., -0.125));
    }

    #[test]
    fn axis_sweep_respects_locks_and_does_not_commit_failure() {
        let t = squares();
        let mut s = Search::new(
            &t,
            &[0, 0, 1, -1, 0, 0, 0, -1],
            Some(&[0., 1., 0., 0., 0., 0.]),
            1,
            1.,
        );
        let mut a = s.input.clone();
        assert!(!compress_axis(&mut s, &mut a, true, false));
        assert_eq!(a, s.input);
        a[1].p.y = 4.;
        assert!(compress_axis(&mut s, &mut a, true, true));
        assert!(s.feasible(&a, EPS));
        assert_eq!(a[0], s.input[0]);
    }

    #[test]
    fn repair_overlap_and_polish_preserve_locked_piece() {
        let t = squares();
        let mut s = Search::new(
            &t,
            &[0, 0, 1, -1, 0, 0, 0, -1],
            Some(&[0., 0., 0., 1., 0., 0.]),
            4,
            2.,
        );
        let initial = s.input.clone();
        assert!(!s.feasible(&initial, EPS));
        let mut a = reconcile(&mut s, initial, 3);
        assert!(s.evals > 1 && s.feasible(&a, EPS));
        a[1].p.x += 2.;
        let b = polish(&mut s, a, 3);
        assert!(s.feasible(&b, EPS));
        assert_eq!(b[0], s.input[0]);
        assert_eq!(Search::length(&b), 4.);
    }
}
