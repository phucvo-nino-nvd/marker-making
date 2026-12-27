//! Search a shorter strip using a possibly overlapping working layout.
//! Keep its best feasible predecessor separately for restarts and the caller.
use crate::assign::reassign;
use crate::place::{Insertion, Layout, Placed, Search};
use crate::profile::{EPS, INF, V};
use crate::relax::{compress_axis, lower_bound, reconcile, Energy, Projection};

pub(crate) fn free_turn(s: &Search, i: usize) -> bool {
    s.spec[i].turn < 0 && s.spec[i].group < 0
}

pub(crate) fn area(s: &Search, a: &[Placed], i: usize) -> f64 {
    s.table.shapes[0][a[i].id].area
}

pub(crate) struct Neighborhood {
    insert: Insertion,
    pub lower: f64,
    pub limit: f64,
    pub best: f64,
    pub saved: Layout,
    compacted: Layout,
    pub ids: Vec<usize>,
    pub stress: Vec<f64>,
    spans: Vec<(f64, f64)>,
}

impl Neighborhood {
    pub fn new(s: &mut Search, a: Layout) -> Option<Self> {
        let mut work = Self {
            insert: Insertion::new(),
            lower: lower_bound(s, &a),
            limit: INF,
            best: INF,
            saved: Vec::new(),
            compacted: Vec::new(),
            ids: Vec::with_capacity(s.n),
            stress: vec![0.; s.n],
            spans: Vec::with_capacity(s.n),
        };
        work.compacted = if work.record(s, &a) {
            a
        } else {
            let trial = reconcile(s, a, 4);
            if trial.is_empty() || !work.record(s, &trial) {
                return None;
            }
            trial
        };
        Some(work)
    }

    fn record(&mut self, s: &mut Search, a: &[Placed]) -> bool {
        let length = Search::length(a);
        if length < self.best - 1e-7 && s.feasible(a, EPS) {
            self.best = length;
            self.saved.clear();
            self.saved.extend_from_slice(a);
            return true;
        }
        false
    }

    pub fn extract(&mut self, s: &mut Search, a: &[Placed]) -> bool {
        if self.record(s, a) {
            return true;
        }
        let mut b = std::mem::take(&mut self.compacted);
        b.copy_from_slice(a);
        let accepted = compress_axis(s, &mut b, false, false) && self.record(s, &b);
        self.compacted = b;
        accepted
    }

    // Restart at a shorter length. Move free pieces uniformly or cut a
    // random vertical slice out of the strip before continuous separation.
    pub fn contract(&mut self, s: &mut Search, working: &mut Layout, amount: f64) {
        self.limit = self.lower.max(self.best - amount);
        working.clone_from(&self.saved);
        let cut = s.random() * self.best;
        let uniform = s.pick(2) != 0;
        for (i, q) in working.iter_mut().enumerate() {
            if s.spec[i].locked {
                continue;
            }
            if uniform {
                q.p.x *= self.limit / self.best;
            } else {
                q.p.x -= (q.p.x - cut).clamp(0., self.best - self.limit);
            }
        }
    }

    // Attribute each wall or pair violation to the pieces involved.
    fn load(&mut self, s: &Search, a: &[Placed]) -> f64 {
        self.stress.fill(0.);
        let mut sum = 0.;
        for (i, p) in a.iter().enumerate() {
            let wall = (p.end() - self.limit).max(0.);
            sum += wall * wall;
            self.stress[i] += wall * wall;
            for (j, q) in a[..i].iter().enumerate() {
                let d = p.p - q.p;
                let r = p.half + q.half;
                if d.x.abs() >= r.x || d.y.abs() >= r.y {
                    continue;
                }
                let mut pr = Projection::default();
                if pr.inside(&s.table.get(q.id, p.id, false), d) {
                    self.stress[i] += pr.best;
                    self.stress[j] += pr.best;
                    sum += pr.best;
                }
            }
        }
        sum
    }

    fn choose(&self, s: &mut Search, a: &[Placed]) -> Option<usize> {
        let mut winner = None;
        let mut top = -1.;
        let power = s.random() * 0.9;
        for i in 0..s.n {
            if s.spec[i].locked {
                continue;
            }
            let value = (1e-15 + self.stress[i]) * (area(s, a, i) + 1.).powf(-power);
            let score = value / (-s.random().max(1e-12).ln()).max(1e-10);
            if score > top {
                winner = Some(i);
                top = score;
            }
        }
        winner
    }

    // Scan forbidden horizontal intervals, including exact box contacts.
    // Negative gaps are intentional here. They incur a separation penalty.
    pub fn relocate(&mut self, s: &mut Search, a: &mut [Placed], i: usize, levels: usize) {
        let item = a[i];
        let h = item.half;
        let (min_y, max_y) = (h.y, s.w - h.y);
        let (min_x, max_x) = (h.x, self.limit - h.x);
        if max_x < min_x || max_y < min_y {
            return;
        }
        self.ids.clear();
        self.insert.events.clear();
        for (j, q) in a.iter().enumerate() {
            if i == j {
                continue;
            }
            self.ids.push(j);
            let y0 = q.p.y - q.half.y - h.y;
            let y1 = q.p.y + q.half.y + h.y;
            if y0 >= min_y {
                self.insert.events.push(y0);
            }
            if y1 <= max_y {
                self.insert.events.push(y1);
            }
        }
        let mut solution = item;
        let mut cost = INF;
        let early = s.pick(2) != 0;
        let radius = (0.15 + 0.65 * s.random()) * h.x.max(h.y);
        let weight = 0.0001 + 0.00035 * s.random();
        let start = s.random();
        for flip in 0..=free_turn(s, i) as usize {
            let id = item.id ^ flip;
            self.insert.prepare(s, a, &self.ids, h, id);
            let mut sweep = |s: &mut Search, y: f64| {
                self.spans.clear();
                for o in &self.insert.obs {
                    let d = y - o.y;
                    if d.abs() >= o.hh - EPS {
                        continue;
                    }
                    let l = o.x + o.band.lo(d);
                    let r = o.x + o.band.hi(d);
                    if l < max_x && r > min_x {
                        self.spans.push((l, r));
                    }
                }
                self.spans
                    .sort_unstable_by(|a, b| a.partial_cmp(b).unwrap());
                let mut frontier = min_x;
                let mut probe = |lo: f64, hi: f64| {
                    let x = if hi > lo {
                        if early {
                            lo
                        } else {
                            hi
                        }
                    } else {
                        (0.5 * (lo + hi)).clamp(min_x, max_x)
                    };
                    let penalty = (lo - hi).max(0.);
                    if penalty >= cost {
                        return;
                    }
                    let p = V::new(x, y);
                    if flip == 0 && (item.p - p).norm2() < radius * radius {
                        return;
                    }
                    let edge = if early { x } else { self.limit - x };
                    let val = penalty + weight * edge + s.random() * 0.05;
                    if val < cost {
                        cost = val;
                        solution = Placed { p, half: h, id };
                    }
                };
                for &(l, r) in &self.spans {
                    if r > frontier {
                        probe(frontier, l);
                        frontier = r;
                    }
                }
                probe(frontier, max_x);
            };
            for level in 0..levels {
                sweep(
                    s,
                    min_y + (max_y - min_y) * ((level as f64 + start) / levels as f64),
                );
            }
            sweep(s, min_y);
            sweep(s, max_y);
            let n = self.insert.events.len();
            for _ in 0..levels.min(n) {
                let y = self.insert.events[s.pick(n)];
                sweep(s, y);
            }
        }
        a[i] = solution;
    }

    pub fn exchange(&self, s: &mut Search, a: &mut [Placed], i: usize) {
        let mut other = None;
        let mut top = INF;
        let h = a[i].half;
        for (j, b) in a.iter().enumerate() {
            if j == i || s.spec[j].locked || b.id / 2 == a[i].id / 2 {
                continue;
            }
            let q = b.half;
            let u = (q.x - h.x) / (q.x + h.x);
            let v = (q.y - h.y) / (q.y + h.y);
            let w = (area(s, a, j) - area(s, a, i)).abs() / (area(s, a, j) + area(s, a, i));
            let score = (u * u + v * v + w * w + 1e-4) * (0.005 + s.random());
            if score < top {
                top = score;
                other = Some(j);
            }
        }
        let Some(j) = other else { return };
        (a[i].p, a[j].p) = (a[j].p, a[i].p);
        if free_turn(s, i) && free_turn(s, j) && s.pick(5) != 0 {
            let diff = (a[i].id ^ a[j].id) & 1;
            a[i].id ^= diff;
            a[j].id ^= diff;
        } else if free_turn(s, i) && s.pick(2) == 0 {
            a[i].id ^= 1;
        }
    }

    fn patch(&mut self, s: &mut Search, a: &mut [Placed], center: usize) {
        let mut distance = Vec::new();
        let v = a[center].p;
        let scale = 0.25 + 3. * s.random();
        for (i, p) in a.iter().enumerate() {
            if !s.spec[i].locked {
                let d = v - p.p;
                let cost = (d.x * d.x + scale * d.y * d.y) * (0.2 + s.random());
                distance.push((cost, i));
            }
        }
        let k = distance.len().min(3 + s.pick(14));
        let cmp = |x: &(f64, usize), y: &(f64, usize)| x.partial_cmp(y).unwrap();
        if k < distance.len() {
            distance.select_nth_unstable_by(k, cmp);
        }
        distance[..k].sort_unstable_by(cmp);
        let mut todo: Vec<_> = distance[..k].iter().map(|&(_, i)| i).collect();
        let mut keys = vec![0.; s.n];
        for &i in &todo {
            keys[i] = area(s, a, i) * (0.2 + 1.8 * s.random());
        }
        todo.sort_unstable_by(|&i, &j| keys[j].partial_cmp(&keys[i]).unwrap());
        self.insert.fill(s, a, &todo, 4, 56);
    }
}

pub(crate) fn neighborhood(s: &mut Search, a: Layout, levels: usize, alternate: bool) -> Layout {
    let Some(mut work) = Neighborhood::new(s, a) else {
        return Vec::new();
    };
    let mut stall = 0;
    let mut scale = 0.006 + 0.025 * s.random();
    let mut score = INF;
    let mut working = Layout::new();
    let mut trial = Layout::new();
    let mut previous_stress = vec![0.; s.n];
    for _ in 0..levels {
        if s.expired() || work.best <= work.lower + EPS {
            break;
        }
        if working.is_empty() || stall >= 6 {
            if stall >= 6 {
                scale = if scale > 0.002 {
                    scale * 0.45
                } else {
                    0.004 + 0.016 * s.random()
                };
            }
            work.contract(s, &mut working, s.w * scale);
            Energy::new(work.limit).solve(s, &mut working, 135);
            score = work.load(s, &working);
            stall = 0;
            if work.extract(s, &working) {
                working.clear();
                scale = (scale * 1.2).min(0.05);
                continue;
            }
        }
        trial.clone_from(&working);
        let Some(i) = work.choose(s, &working) else {
            break;
        };
        match s.pick(10) {
            0..=4 => {
                let levels = 40 + s.pick(60);
                work.relocate(s, &mut trial, i, levels);
            }
            5..=6 => {
                if !alternate || !reassign(s, work.limit, &mut trial, i) {
                    work.exchange(s, &mut trial, i);
                }
            }
            7..=8 => work.patch(s, &mut trial, i),
            _ if free_turn(s, i) => trial[i].id ^= 1,
            _ => work.relocate(s, &mut trial, i, 48),
        }
        Energy::new(work.limit).solve(s, &mut trial, 120);
        // The working layout stays untouched during the trial. Keep its
        // exact per-item loads to avoid another pair scan on rejection.
        std::mem::swap(&mut work.stress, &mut previous_stress);
        let val = work.load(s, &trial);
        if (val < score + 1e-9 || val < 0.01 || stall >= 4) && work.extract(s, &trial) {
            scale = (scale * 1.08).min(0.05);
            working.clear();
            stall = 0;
            continue;
        }
        if val < score - 1e-10 || (val <= 1.2 * score + 0.0001 && s.pick(3) == 0) {
            stall = if val < 0.975 * score { 0 } else { stall + 1 };
            std::mem::swap(&mut working, &mut trial);
            score = val;
        } else {
            std::mem::swap(&mut work.stress, &mut previous_stress);
            stall += 1;
        }
    }
    work.saved
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::guided::guide;
    use crate::profile::Tables;

    #[test]
    fn warm_search_shortens_the_strip_without_moving_the_lock() {
        let mut table = Tables::new(10.);
        table.add(&[
            V::new(0., 0.),
            V::new(10., 0.),
            V::new(10., 10.),
            V::new(0., 10.),
        ]);
        let data = [0, 0, 1, -1, 0, -1, 0, 0, 0, -1, 0, 0];
        let poses = [0., 0., 0., 20., 0., 180., 40., 0., 180.];
        for style in [12, 13, 14] {
            let mut s = Search::new(&table, &data, Some(&poses), 411, 2.);
            let input = s.input.clone();
            let out = match style {
                13 => guide(&mut s, input, 3),
                _ => neighborhood(&mut s, input, 3, style == 14),
            };
            assert_eq!(out.len(), 3);
            assert!(s.feasible(&out, EPS));
            assert!(Search::length(&out) < Search::length(&s.input));
        }
    }
}
