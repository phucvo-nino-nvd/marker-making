//! Feasibility checks, reproducible random choices and bottom-left insertion.
use crate::profile::{Band, Tables, EPS, INF, V};
use std::time::{Duration, Instant};

#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Placed {
    pub p: V,
    pub half: V,
    /// Twice the source shape index plus the half-turn bit.
    pub id: usize,
}

impl Placed {
    pub fn start(&self) -> f64 {
        self.p.x - self.half.x
    }
    pub fn end(&self) -> f64 {
        self.p.x + self.half.x
    }
}

pub type Layout = Vec<Placed>;

#[derive(Clone, Copy, Debug)]
pub struct Spec {
    pub shape: usize,
    pub turn: i32,
    pub locked: bool,
    pub group: i32,
}

// std::mt19937_64. Keep the state transition and the sampling functions
// separate: pick uses raw modulo, whereas std::shuffle uses uniform draws.
const N: usize = 312;
pub struct Rng {
    state: [u64; N],
    index: usize,
}

impl Rng {
    pub fn new(seed: u64) -> Self {
        let mut state = [0; N];
        state[0] = seed;
        for i in 1..N {
            let prev = state[i - 1];
            state[i] = 6364136223846793005u64
                .wrapping_mul(prev ^ (prev >> 62))
                .wrapping_add(i as u64);
        }
        Self { state, index: N }
    }

    fn twist(&mut self) {
        const LOW: u64 = (1 << 31) - 1;
        for i in 0..N {
            let v = (self.state[i] & !LOW) | (self.state[(i + 1) % N] & LOW);
            let mask = if v & 1 == 1 { 0xb5026f5aa96619e9 } else { 0 };
            self.state[i] = self.state[(i + 156) % N] ^ (v >> 1) ^ mask;
        }
        self.index = 0;
    }

    pub fn next_u64(&mut self) -> u64 {
        if self.index == N {
            self.twist();
        }
        let mut v = self.state[self.index];
        self.index += 1;
        v ^= (v >> 29) & 0x5555555555555555;
        v ^= (v << 17) & 0x71d67fffeda60000;
        v ^= (v << 37) & 0xfff7eee000000000;
        v ^ (v >> 43)
    }

    pub fn random(&mut self) -> f64 {
        // generate_canonical<double,52> uses a single 64-bit engine result.
        let x = self.next_u64() as f64 / 18446744073709551616.;
        x.min(f64::from_bits(1f64.to_bits() - 1))
    }

    pub fn pick(&mut self, k: usize) -> usize {
        (self.next_u64() % k as u64) as usize
    }

    fn uniform(&mut self, range: usize) -> usize {
        let r = range as u64;
        loop {
            let product = (self.next_u64() as u128) * (r as u128);
            let low = product as u64;
            if low >= r || low >= r.wrapping_neg() % r {
                return (product >> 64) as usize;
            }
        }
    }

    /// Match libstdc++'s paired Fisher-Yates draws, including the leading
    /// single swap for even lengths. This preserves later search seeds.
    pub fn shuffle<T>(&mut self, a: &mut [T]) {
        let n = a.len();
        if n < 2 {
            return;
        }
        if u64::MAX / (n as u64) < n as u64 {
            for i in 1..n {
                a.swap(i, self.uniform(i + 1));
            }
            return;
        }
        let mut i = 1;
        if n % 2 == 0 {
            a.swap(1, self.uniform(2));
            i += 1;
        }
        while i < n {
            let r = i + 2;
            let both = self.uniform((i + 1) * r);
            a.swap(i, both / r);
            a.swap(i + 1, both % r);
            i += 2;
        }
    }
}

pub struct Search<'a> {
    pub table: &'a Tables,
    pub w: f64,
    pub n: usize,
    pub spec: Vec<Spec>,
    pub input: Layout,
    // Reused by insertion and feasibility checks. No storage is needed
    // when every item's orientation is independent.
    group_turns: Vec<i32>,
    pub rng: Rng,
    pub deadline: Instant,
    pub probes: u64,
    pub pairs: u64,
    pub evals: u64,
}

impl<'a> Search<'a> {
    pub fn new(
        table: &'a Tables,
        data: &[i32],
        poses: Option<&[f64]>,
        seed: u64,
        seconds: f64,
    ) -> Self {
        let rng = Rng::new(seed);
        let deadline = Instant::now() + Duration::from_secs_f64(seconds.max(0.));
        let n = data.len() / 4;
        assert!(
            data.len() == 4 * n && poses.is_none_or(|p| p.len() == 3 * n),
            "item count"
        );
        let warm = poses.is_some();
        let mut spec = Vec::with_capacity(n);
        let mut input = Vec::with_capacity(n);
        let mut groups = 0;
        for (i, row) in data.chunks_exact(4).enumerate() {
            let (base, turn, locked, group) = (row[0], row[1], row[2] != 0, row[3]);
            assert!(
                base >= 0
                    && (-1..=1).contains(&turn)
                    && group >= -1
                    && group < n as i32
                    && (!locked || warm),
                "item"
            );
            let shape = 2 * base as usize;
            groups = groups.max((group + 1) as usize);
            spec.push(Spec {
                shape,
                turn,
                locked,
                group,
            });
            let half = table.shapes[0][shape].half;
            let mut origin = V::default();
            let mut angle = turn;
            if let Some(values) = poses {
                origin = V::new(values[3 * i], values[3 * i + 1]);
                assert!(origin.x.is_finite() && origin.y.is_finite(), "pose");
                if angle < 0 {
                    angle = i32::from(values[3 * i + 2] == 180.);
                }
            }
            assert!(2. * half.y <= table.w + EPS, "height");
            input.push(Placed {
                p: origin + half,
                half,
                id: shape + angle.max(0) as usize,
            });
        }
        Self {
            table,
            w: table.w,
            n,
            spec,
            input,
            group_turns: vec![-1; groups],
            rng,
            deadline,
            probes: 0,
            pairs: 0,
            evals: 0,
        }
    }

    pub fn random(&mut self) -> f64 {
        self.rng.random()
    }
    pub fn pick(&mut self, k: usize) -> usize {
        self.rng.pick(k)
    }
    pub fn expired(&self) -> bool {
        Instant::now() >= self.deadline
    }
    pub fn length(a: &[Placed]) -> f64 {
        a.iter().map(Placed::end).fold(0., f64::max)
    }

    pub fn feasible(&mut self, a: &[Placed], tol: f64) -> bool {
        if a.len() != self.n {
            return false;
        }
        self.group_turns.fill(-1);
        for (i, b) in a.iter().enumerate() {
            let s = self.spec[i];
            if !b.p.x.is_finite()
                || !b.p.y.is_finite()
                || b.start() < -tol
                || b.p.y - b.half.y < -tol
                || b.p.y + b.half.y > self.w + tol
            {
                return false;
            }
            if s.locked && (b.p - self.input[i].p).norm2() > tol * tol {
                return false;
            }
            let turn = (b.id & 1) as i32;
            if s.turn >= 0 && s.turn != turn {
                return false;
            }
            if s.group >= 0 {
                let bit = &mut self.group_turns[s.group as usize];
                if *bit >= 0 && *bit != turn {
                    return false;
                }
                *bit = turn;
            }
            for p in &a[..i] {
                let d = b.p - p.p;
                if d.x.abs() >= p.half.x + b.half.x - tol || d.y.abs() >= p.half.y + b.half.y - tol
                {
                    continue;
                }
                let f = self.table.get(p.id, b.id, false);
                if d.x < f.hi(d.y) - tol && d.x > f.lo(d.y) + tol {
                    return false;
                }
            }
        }
        true
    }
}

pub struct Obstacle {
    pub x: f64,
    pub y: f64,
    pub first: f64,
    pub last: f64,
    pub hh: f64,
    pub band: Band,
}

#[derive(Default)]
pub struct Insertion {
    pub obs: Vec<Obstacle>,
    pending: Vec<(f64, f64)>,
    pub events: Vec<f64>,
}

impl Insertion {
    pub fn new() -> Self {
        Self::default()
    }

    // Obstacles are sorted by the left edge of the bounding box. Advancing
    // past a contact can enter an earlier interval, so revisit pending ones.
    fn free_x(
        s: &mut Search,
        obs: &[Obstacle],
        pending: &mut Vec<(f64, f64)>,
        mut x: f64,
        y: f64,
        cutoff: f64,
    ) -> f64 {
        s.probes += 1;
        pending.clear();
        for o in obs {
            if o.first >= x - EPS {
                break;
            }
            let d = y - o.y;
            if o.last <= x + EPS || d.abs() >= o.hh - EPS {
                continue;
            }
            s.pairs += 1;
            let hi = o.x + o.band.hi(d);
            if hi <= x + EPS {
                continue;
            }
            let lo = o.x + o.band.lo(d);
            if lo >= x - EPS {
                pending.push((lo, hi));
                continue;
            }
            x = hi;
            let mut k = 0;
            while k < pending.len() {
                let (l, r) = pending[k];
                if l >= x - EPS {
                    k += 1;
                    continue;
                }
                pending.swap_remove(k);
                if r > x + EPS {
                    x = r;
                    k = 0;
                }
            }
            if x >= cutoff {
                break;
            }
        }
        x
    }

    pub fn prepare(&mut self, s: &Search, a: &[Placed], ids: &[usize], h: V, id: usize) {
        self.obs.clear();
        self.obs.reserve(ids.len());
        for &j in ids {
            let q = a[j];
            let (p, v) = (q.p, q.half);
            self.obs.push(Obstacle {
                x: p.x,
                y: p.y,
                first: p.x - v.x - h.x,
                last: p.x + v.x + h.x,
                hh: v.y + h.y,
                band: s.table.get(q.id, id, false),
            });
        }
    }

    // Probe a grid and exact box contacts, then refine around the best point.
    #[allow(clippy::too_many_arguments)]
    fn place(
        &mut self,
        s: &mut Search,
        a: &[Placed],
        ids: &[usize],
        b: Placed,
        free_turn: bool,
        levels: usize,
        weight: f64,
        top: bool,
    ) -> Placed {
        let w = s.w;
        let h = b.half;
        let mut best = b;
        let mut cost = INF;
        let step = (w - 2. * h.y).max(0.) / levels as f64;
        self.events.clear();
        for &j in ids {
            let l = a[j].p.y - a[j].half.y - h.y;
            let r = a[j].p.y + a[j].half.y + h.y;
            if l >= h.y {
                self.events.push(l);
            }
            if r <= w - h.y {
                self.events.push(r);
            }
        }
        for t in 0..=usize::from(free_turn) {
            let shape = b.id ^ t;
            self.prepare(s, a, ids, h, shape);
            let mut probe = |y: f64, best: &mut Placed, cost: &mut f64| {
                let penalty = weight * if top { w - h.y - y } else { y - h.y };
                if *cost <= h.x + penalty + EPS {
                    return;
                }
                let x = Self::free_x(s, &self.obs, &mut self.pending, h.x, y, *cost - penalty);
                if x + penalty < *cost - EPS {
                    *cost = x + penalty;
                    *best = Placed {
                        p: V::new(x, y),
                        half: h,
                        id: shape,
                    };
                }
            };
            for i in 0..=levels {
                let y = if top {
                    w - h.y - step * i as f64
                } else {
                    h.y + step * i as f64
                };
                probe(y, &mut best, &mut cost);
            }
            for &y in &self.events {
                probe(y, &mut best, &mut cost);
            }
            if best.id == shape && cost.is_finite() {
                let mut stride = step * 0.5;
                while stride > 0.02 {
                    let y = best.p.y;
                    probe(h.y.max(y - stride), &mut best, &mut cost);
                    probe((w - h.y).min(y + stride), &mut best, &mut cost);
                    stride *= 0.5;
                }
            }
        }
        best
    }

    pub fn fill(
        &mut self,
        s: &mut Search,
        a: &mut [Placed],
        todo: &[usize],
        style: i32,
        levels: usize,
    ) {
        assert!(levels > 0, "levels");
        let mut missing = vec![false; a.len()];
        for &i in todo {
            missing[i] = true;
        }
        let mut ids = Vec::with_capacity(a.len());
        s.group_turns.fill(-1);
        for (i, spec) in s.spec.iter().enumerate() {
            if !missing[i] {
                ids.push(i);
            }
            if spec.group >= 0 && (!missing[i] || spec.turn >= 0) {
                s.group_turns[spec.group as usize] = (a[i].id & 1) as i32;
            }
        }
        crate::profile::reference_sort(&mut ids, |&i, &j| a[i].start() < a[j].start());
        let weight = if style <= 0 {
            0.
        } else if style == 1 {
            0.015
        } else {
            s.random() * 0.16
        };
        let top = style >= 2 && s.pick(2) != 0;
        for &i in todo {
            let spec = s.spec[i];
            let mut angle = spec.turn;
            if angle < 0 && spec.group >= 0 {
                let group = spec.group as usize;
                if s.group_turns[group] < 0 {
                    s.group_turns[group] = if style <= 1 {
                        (spec.group + style) % 2
                    } else {
                        s.pick(2) as i32
                    };
                }
                angle = s.group_turns[group];
            }
            if angle >= 0 {
                a[i].id = spec.shape + angle as usize;
            } else if style >= 2 {
                a[i].id = spec.shape + s.pick(2);
            }
            a[i] = self.place(s, a, &ids, a[i], angle < 0, levels, weight, top);
            let pos = ids.partition_point(|&j| a[j].start() < a[i].start());
            ids.insert(pos, i);
        }
    }

    pub fn construct(&mut self, s: &mut Search, style: i32, levels: usize) -> Layout {
        let mut a = s.input.clone();
        let mut todo = Vec::with_capacity(a.len());
        let mut key = vec![0.; a.len()];
        let power = if style > 3 { s.random() * 0.7 } else { 0. };
        for (i, b) in a.iter().enumerate() {
            if s.spec[i].locked {
                continue;
            }
            todo.push(i);
            let area = s.table.shapes[0][b.id].area;
            let h = b.half;
            key[i] = match style {
                0 => area,
                1 => h.x * h.y,
                2 => h.x * h.y.sqrt(),
                3 => h.x.max(h.y) * area.sqrt(),
                _ => (area + 4. * power * h.x * h.y) * (1. + (s.random() * 2. - 1.) * power),
            };
        }
        todo.sort_by(|&i, &j| key[j].total_cmp(&key[i]));
        self.fill(s, &mut a, &todo, style, levels);
        a
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mt19937_64_and_paired_shuffle() {
        let mut rng = Rng::new(5489);
        assert_eq!(rng.next_u64(), 14514284786278117030);
        assert_eq!(rng.next_u64(), 4620546740167642908);
        for _ in 2..9999 {
            rng.next_u64();
        }
        assert_eq!(rng.next_u64(), 9981545732273789042);
        let mut even = [0, 1, 2, 3];
        Rng::new(5489).shuffle(&mut even);
        assert_eq!(even, [2, 1, 0, 3]);
        let mut odd = [0, 1, 2, 3, 4];
        Rng::new(5489).shuffle(&mut odd);
        assert_eq!(odd, [4, 3, 1, 2, 0]);
    }

    #[test]
    fn locked_contact_and_group_turns() {
        let mut t = Tables::new(2.);
        t.add(&[
            V::new(0., 0.),
            V::new(3., 0.),
            V::new(3., 2.),
            V::new(0., 2.),
        ]);
        let data = [0, -1, 1, 0, 0, -1, 0, 0, 0, 0, 0, -1];
        let poses = [3., 0., 180., 0., 0., 0., 0., 0., 0.];
        let mut s = Search::new(&t, &data, Some(&poses), 9, 1.);
        let mut a = Insertion::new().construct(&mut s, 2, 16);
        assert_eq!(Search::length(&a), 9.);
        assert!(s.feasible(&a, EPS));
        assert_eq!(a[0], s.input[0]);
        assert_eq!(a[1].id, 1);
        assert!(s.pairs > 0 && s.probes > 0);
        a[1].id ^= 1;
        assert!(!s.feasible(&a, EPS));
        a[1].id ^= 1;
        a[0].p.x += 2. * EPS;
        assert!(!s.feasible(&a, EPS));
    }

    #[test]
    fn group_angles_reset_between_insertions_and_checks() {
        let mut t = Tables::new(2.);
        t.add(&[
            V::new(0., 0.),
            V::new(3., 0.),
            V::new(3., 2.),
            V::new(0., 2.),
        ]);
        let mut s = Search::new(&t, &[0, -1, 0, 0, 0, -1, 0, 0], None, 1, 1.);
        let mut insert = Insertion::new();
        let a = insert.construct(&mut s, 0, 8);
        let b = insert.construct(&mut s, 1, 8);
        assert!(a.iter().all(|p| p.id == 0));
        assert!(b.iter().all(|p| p.id == 1));
        assert!(s.feasible(&a, EPS));
        assert!(!s.feasible(&[b[0], a[1]], EPS));
        assert!(s.feasible(&b, EPS));
    }

    #[test]
    fn triangle_contact_inside_overlapping_boxes() {
        let mut t = Tables::new(2.);
        t.add(&[V::new(0., 0.), V::new(4., 0.), V::new(0., 2.)]);
        let mut s = Search::new(&t, &[0, 0, 0, -1, 0, 1, 0, -1], None, 1, 1.);
        assert!(s.group_turns.is_empty());
        let mut a = Insertion::new().construct(&mut s, 0, 8);
        assert_eq!(Search::length(&a), 4.);
        assert!(s.feasible(&a, EPS));
        a[0].p.x += 2. * EPS;
        assert!(!s.feasible(&a, EPS));
    }
}
