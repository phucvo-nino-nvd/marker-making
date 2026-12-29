//! Guided separation with dynamic costs for persistent overlaps.
//! Raw loss stays comparable across changes to the penalty weights.
use crate::improve::{area, free_turn, Neighborhood};
use crate::place::{Layout, Placed, Search};
use crate::profile::{Band, EPS, INF, V};
use crate::relax::{Energy, Projection};

struct Guide {
    work: Neighborhood,
    weights: Vec<f64>,
    hits: Vec<(usize, usize, f64)>,
    priority: Vec<f64>,
    active: Vec<usize>,
    penalized: Vec<usize>,
    bands: Vec<[Option<Band>; 2]>,
}

#[derive(Clone, Copy)]
struct Destination {
    block: Placed,
    cost: f64,
    descent: V,
    norm: f64,
}

impl Guide {
    fn new(work: Neighborhood) -> Self {
        let n = work.saved.len();
        Self {
            work,
            weights: vec![1.; n * n],
            priority: vec![0.; n],
            active: Vec::with_capacity(n),
            hits: Vec::with_capacity(n * 3),
            penalized: Vec::with_capacity(20 * n),
            bands: vec![[None, None]; n],
        }
    }

    fn inspect(&mut self, s: &Search, a: &[Placed], change: bool) -> f64 {
        let n = s.n;
        self.work.stress.fill(0.);
        self.hits.clear();
        let mut sum = 0.;
        let mut worst: f64 = 0.;
        let mut hit = |i: usize, j: usize, d: f64| {
            if d < 1e-16 {
                return;
            }
            self.hits.push((i, j, d));
            worst = worst.max(d);
            sum += d;
            let mult = d * self.weights[i * n + j];
            self.work.stress[i] += mult;
            if j != i {
                self.work.stress[j] += mult;
            }
        };
        for (i, p) in a.iter().enumerate() {
            let wall = (p.end() - self.work.limit).max(0.);
            hit(i, i, 2. * wall * wall);
            for (j, q) in a[..i].iter().enumerate() {
                let d = p.p - q.p;
                if d.x.abs() >= q.half.x + p.half.x || d.y.abs() >= q.half.y + p.half.y {
                    continue;
                }
                let mut pr = Projection::default();
                if pr.inside(&s.table.get(q.id, p.id, false), d) {
                    hit(i, j, pr.best);
                }
            }
        }
        self.active.clear();
        for i in 0..n {
            if !s.spec[i].locked && self.work.stress[i] > 0. {
                self.active.push(i);
            }
        }
        if change && worst > 0. {
            // Track each pair once, but update both directions in the matrix.
            for &k in &self.penalized {
                let (i, j) = (k / n, k % n);
                self.weights[k] = 1. + 0.962 * (self.weights[k] - 1.);
                self.weights[j * n + i] = self.weights[k];
            }
            for &(i, j, d) in &self.hits {
                let k = i * n + j;
                if self.weights[k] == 1. {
                    self.penalized.push(k);
                }
                let rise = (d / worst).sqrt();
                self.weights[k] = (self.weights[k] * (1. + 0.33 * rise) + 0.04 * rise).min(32.);
                self.weights[j * n + i] = self.weights[k];
            }
        }
        sum
    }

    // Unseen loss terms are nonnegative. A partial cost above the cutoff
    // cannot win, so its gradient need not be completed.
    fn evaluate(
        &mut self,
        s: &mut Search,
        a: &[Placed],
        i: usize,
        q: Placed,
        cutoff: f64,
    ) -> Destination {
        s.probes += 1;
        let delta = V::new(
            (q.half.x - q.p.x).max(0.) - (q.end() - self.work.limit).max(0.),
            (q.half.y - q.p.y).max(0.) - (q.p.y + q.half.y - s.w).max(0.),
        );
        let mult = 2. * self.weights[i * s.n + i];
        let mut dest = Destination {
            block: q,
            cost: mult * delta.norm2(),
            descent: delta * mult,
            norm: if delta.norm2() > 0. { mult } else { 0. },
        };
        if dest.cost >= cutoff {
            return dest;
        }
        for &j in &self.work.ids {
            let b = a[j];
            let d = q.p - b.p;
            if d.x.abs() >= q.half.x + b.half.x || d.y.abs() >= q.half.y + b.half.y {
                continue;
            }
            s.pairs += 1;
            let band =
                self.bands[j][q.id & 1].get_or_insert_with(|| s.table.get(b.id, q.id, false));
            let mut pr = Projection::default();
            if !pr.inside(band, d) {
                continue;
            }
            let w = self.weights[i * s.n + j];
            dest.cost += w * pr.best;
            if dest.cost >= cutoff {
                break;
            }
            dest.descent = dest.descent - pr.d * w;
            dest.norm += w;
        }
        dest
    }

    fn search_one(
        &mut self,
        s: &mut Search,
        a: &mut [Placed],
        i: usize,
        samples: usize,
        diversify: bool,
    ) -> bool {
        // A search holds all neighbours fixed. Reuse only the profiles that
        // we actually query, once per neighbour and half-turn. The next
        // search may change either piece identity, so invalidate both slots.
        self.bands.fill([None, None]);
        self.work.ids.clear();
        self.work.ids.extend((0..s.n).filter(|&j| j != i));
        let orig = a[i];
        let start = self.evaluate(s, a, i, orig, INF);
        if !diversify && start.cost < 1e-13 {
            return false;
        }
        let range = V::new(
            (self.work.limit - 2. * orig.half.x).max(0.),
            (s.w - 2. * orig.half.y).max(0.),
        );
        let turn = free_turn(s, i);
        let mut pool = [Destination { cost: INF, ..start }; 4];
        if !diversify {
            pool[0] = start;
        }
        let dist2 = 0.08 * (orig.half.x * orig.half.x).min(orig.half.y * orig.half.y);
        // Keep four spatially distinct destinations. A diversification step
        // must leave the old pose even if its objective is already small.
        let mut offer = |guide: &mut Self, s: &mut Search, a: &[Placed], p: Placed| {
            if diversify && (p.p - orig.p).norm2() < dist2 && p.id == orig.id {
                return pool[0].cost;
            }
            let trial = guide.evaluate(s, a, i, p, pool[3].cost);
            if trial.cost >= pool[3].cost {
                return pool[0].cost;
            }
            let mut slot = 3;
            for (j, q) in pool.iter().enumerate() {
                if q.cost == INF {
                    break;
                }
                if q.block.id == p.id && (q.block.p - p.p).norm2() < dist2 {
                    if trial.cost >= q.cost {
                        return pool[0].cost;
                    }
                    slot = j;
                    break;
                }
            }
            pool[slot] = trial;
            while slot > 0 && pool[slot].cost < pool[slot - 1].cost {
                pool.swap(slot, slot - 1);
                slot -= 1;
            }
            pool[0].cost
        };
        let mut best = if diversify { INF } else { start.cost };
        if turn {
            best = offer(
                self,
                s,
                a,
                Placed {
                    id: orig.id ^ 1,
                    ..orig
                },
            );
        }
        if best > 0. {
            let levels = 20 + s.pick(22);
            self.work.relocate(s, a, i, levels);
            let hole = a[i];
            a[i] = orig;
            best = offer(self, s, a, hole);
        }
        for q in 0..samples {
            if best <= 1e-16 {
                break;
            }
            let mut p = orig;
            if turn && s.pick(2) != 0 {
                p.id ^= 1;
            }
            if q % 5 == 0 {
                let step = orig.half.x.min(orig.half.y) * (0.25 + 1.75 * s.random());
                p.p = p.p + V::new(step * (2. * s.random() - 1.), step * (2. * s.random() - 1.));
            } else {
                let mut rx = s.random();
                let mut ry = s.random();
                if q % 9 == 1 {
                    rx = s.pick(2) as f64;
                }
                if q % 6 == 2 {
                    ry = s.pick(2) as f64;
                }
                p.p = orig.half + V::new(range.x * rx, range.y * ry);
            }
            best = offer(self, s, a, p);
        }

        // Backtrack whenever a step encounters a new contact.
        let mut winner = pool[0];
        for mut candidate in pool {
            if candidate.cost == INF || winner.cost <= 1e-16 {
                break;
            }
            let iters = if candidate.cost < start.cost * 1.5 || diversify {
                10
            } else {
                5
            };
            for _ in 0..iters {
                if candidate.cost <= 1e-16
                    || candidate.norm < 1e-12
                    || candidate.descent.norm2() < 1e-14
                {
                    break;
                }
                let mut scale = 1.75 / candidate.norm;
                let mut improved = false;
                for _ in 0..5 {
                    let mut q = candidate.block;
                    q.p = q.p + candidate.descent * scale;
                    let next = self.evaluate(s, a, i, q, candidate.cost);
                    if next.cost + 1e-14 < candidate.cost {
                        candidate = next;
                        improved = true;
                        break;
                    }
                    scale *= 0.5;
                }
                if !improved {
                    break;
                }
            }
            if candidate.cost < winner.cost {
                winner = candidate;
            }
        }
        if winner.cost == INF || (!diversify && winner.cost >= start.cost - 1e-14) {
            return false;
        }
        a[i] = winner.block;
        true
    }

    fn separate(&self, s: &mut Search, trial: &mut [Placed], steps: i32) {
        let mut f = Energy::new(self.work.limit);
        f.weights = Some(&self.weights);
        f.solve(s, trial, steps);
    }
}

pub(crate) fn guide(s: &mut Search, a: Layout, levels: usize) -> Layout {
    let Some(work) = Neighborhood::new(s, a) else {
        return Vec::new();
    };
    let n = s.n;
    let mut g = Guide::new(work);
    let mut current = Layout::new();
    let mut backup = Layout::new();
    let mut stall = 0;
    let mut window = 0;
    let mut best_loss = INF;
    let mut contraction = s.w * (0.006 + 0.035 * s.random());
    for _ in 0..levels {
        if s.expired() || g.work.best <= g.work.lower + EPS {
            break;
        }
        if current.is_empty() || window > 20 {
            if window > 20 {
                contraction *= 0.53;
            }
            if contraction < 0.0006 * s.w {
                contraction = s.w * (0.004 + 0.015 * s.random());
            }
            for &k in &g.penalized {
                g.weights[k] = 1.;
                g.weights[(k % n) * n + k / n] = 1.;
            }
            g.penalized.clear();
            g.work.contract(s, &mut current, contraction);
            g.separate(s, &mut current, 130);
            if g.work.extract(s, &current) {
                current.clear();
                contraction = (s.w * 0.06).min(contraction * 1.1);
                window = 0;
                continue;
            }
            best_loss = g.inspect(s, &current, true);
            backup.clone_from(&current);
            stall = 0;
            window = 0;
        }
        if g.active.is_empty() {
            current.clear();
            contraction *= 0.75;
            continue;
        }
        window += 1;
        let power = 0.25 + 0.5 * s.random();
        for &i in &g.active {
            g.priority[i] =
                g.work.stress[i] * s.random() / area(s, &current, i).max(1.).powf(power);
        }
        let count = g.active.len().min(10 + s.pick(10));
        let cmp = |&i: &usize, &j: &usize| g.priority[j].partial_cmp(&g.priority[i]).unwrap();
        if count < g.active.len() {
            g.active.select_nth_unstable_by(count, cmp);
        }
        g.active[..count].sort_unstable_by(cmp);
        if stall > 0 && stall % 5 == 0 {
            let i = g.active[0];
            if s.pick(2) != 0 {
                g.work.exchange(s, &mut current, i);
            } else {
                g.search_one(s, &mut current, i, 110, true);
            }
        }
        for k in 0..count {
            if s.expired() {
                break;
            }
            let i = g.active[k];
            g.search_one(s, &mut current, i, if k < 3 { 86 } else { 25 }, false);
        }
        g.separate(s, &mut current, if stall % 4 != 0 { 42 } else { 85 });
        let raw = g.inspect(s, &current, true);
        if (raw <= best_loss * 1.01 || stall % 4 == 0) && g.work.extract(s, &current) {
            current.clear();
            contraction = (s.w * 0.06).min(contraction * 1.06);
            window = 0;
            continue;
        }
        stall += 1;
        if raw < best_loss {
            if raw < best_loss * 0.974 {
                stall = 0;
            }
            backup.clone_from(&current);
            best_loss = raw;
        } else if raw > best_loss * 2. + 0.005 || stall > 10 {
            current.clone_from(&backup);
            g.inspect(s, &current, false);
            if stall > 10 {
                window = 30;
            }
        }
    }
    g.work.saved
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::profile::Tables;

    #[test]
    fn cached_envelopes_follow_both_half_turns_and_reset_between_pieces() {
        let mut table = Tables::new(10.);
        table.add(&[V::new(0., 0.), V::new(10., 0.), V::new(0., 10.)]);
        let data = [0, -1, 0, -1, 0, -1, 0, -1];
        let poses = [0., 0., 0., 10., 0., 0.];
        let mut s = Search::new(&table, &data, Some(&poses), 81, 2.);
        let mut a = s.input.clone();
        let mut g = Guide::new(Neighborhood::new(&mut s, a.clone()).unwrap());
        g.work.ids.push(0);
        g.work.limit = 20.;
        a[1].p = a[0].p;
        // At the same centre, the two triangles only fit in opposite turns.
        let same = g.evaluate(&mut s, &a, 1, a[1], INF);
        assert!(same.cost > 0.);
        a[1].id ^= 1;
        let opposite = g.evaluate(&mut s, &a, 1, a[1], INF);
        assert_eq!(opposite.cost, 0.);
        a[1].id ^= 1;
        let again = g.evaluate(&mut s, &a, 1, a[1], INF);
        assert_eq!(again.cost, same.cost);
        assert_eq!(again.descent.x, same.descent.x);
        assert_eq!(again.descent.y, same.descent.y);

        // Rotating the neighbour must invalidate the previous cache entry.
        a[0].id ^= 1;
        assert!(!g.search_one(&mut s, &mut a, 1, 20, false));
        assert_eq!((s.probes, s.pairs), (4, 4));
    }
}
