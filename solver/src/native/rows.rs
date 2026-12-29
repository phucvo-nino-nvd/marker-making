//! Style 16. Search repeated columns of principal pieces, then insert
//! the remaining items in the unoccupied space. Coordinates are in mm.
use std::collections::{BTreeMap, HashSet};
use std::time::Instant;

use crate::place::{Insertion, Layout, Placed, Rng, Search};
use crate::profile::{Band, Tables, EPS, INF, V};
use crate::relax::{compress_axis, reconcile};

const DEPTH: usize = 9;
const KEEP: usize = 44;
const GRID: usize = 40;

#[derive(Clone, Copy, Default)]
struct Step {
    dx: f64,
    dy: f64,
}

struct Pair {
    step: Step,
    band: Band,
}

#[derive(Clone, Copy, Default)]
struct Item {
    x: f64,
    y: f64,
    k: usize,
}

#[derive(Clone, Copy)]
struct Row {
    items: [Item; DEPTH],
    n: usize,
    area: f64,
    left: f64,
    right: f64,
    high: f64,
    value: f64,
    sig: u64,
}

impl Row {
    fn empty() -> Self {
        Self {
            items: [Item::default(); DEPTH],
            n: 0,
            area: 0.,
            left: INF,
            right: -INF,
            high: 0.,
            value: 0.,
            sig: 0,
        }
    }
}

// Mirrored columns often tie. Preserve the reference order while moving
// only small keys and indices rather than the large fixed arrays in Row.
fn rank(rows: &mut [(f64, usize)]) {
    crate::profile::reference_sort(rows, |x, y| x.0 > y.0);
}

struct Run<'a> {
    table: &'a Tables,
    pitch: f64,
    ids: Vec<usize>,
    h: Vec<V>,
    area: Vec<f64>,
    lut: Vec<Pair>,
    cap: Vec<usize>,
    keys: Vec<u64>,
    rng: Rng,
    phase_weight: f64,
    noisy: f64,
}

impl<'a> Run<'a> {
    fn new(
        table: &'a Tables,
        pitch: f64,
        kinds: &[(usize, usize)],
        fixed: bool,
        seed: u64,
        phase_weight: f64,
        noisy: f64,
    ) -> Self {
        let mut run = Self {
            table,
            pitch,
            ids: Vec::new(),
            h: Vec::new(),
            area: Vec::new(),
            lut: Vec::new(),
            cap: Vec::new(),
            keys: Vec::new(),
            rng: Rng::new(seed),
            phase_weight,
            noisy,
        };
        for &(shape, limit) in kinds {
            let key = run.rng.next_u64();
            for bit in 0..=usize::from(!fixed) {
                let id = shape * 2 + bit;
                let b = &table.shapes[0][id];
                if b.half.x > pitch + EPS || b.half.y * 2. > table.w + EPS || limit == 0 {
                    continue;
                }
                if table.get(id, id, false).hi(0.) > pitch + EPS {
                    continue;
                }
                run.ids.push(id);
                run.h.push(b.half);
                run.area.push(b.area);
                run.keys.push(key);
                run.cap.push(limit);
            }
        }
        run
    }

    // Vertical separation includes the two neighbouring copies either side.
    fn need(&self, f: &Band, r: f64, mut dx: f64) -> f64 {
        dx -= (dx / self.pitch).round() * self.pitch;
        let mut d: f64 = 0.;
        for k in -2..=2 {
            let u = dx + k as f64 * self.pitch;
            if u.abs() < r - EPS {
                d = d.max(f.hi(u));
            }
        }
        d
    }

    fn best(&self, a: usize, b: usize) -> Pair {
        let mut score = INF;
        let mut z = Step::default();
        let f = self.table.get(self.ids[a], self.ids[b], true);
        let width = self.h[a].x + self.h[b].x;
        let mut probe = |x: f64, z: &mut Step| {
            let d = self.need(&f, width, x);
            let q = d + self.phase_weight * x.abs();
            if q < score {
                *z = Step { dx: x, dy: d };
                score = q;
            }
        };
        probe(0., &mut z);
        let step = self.pitch / GRID as f64;
        for i in 1..=GRID / 2 {
            probe(i as f64 * step, &mut z);
            probe(-(i as f64) * step, &mut z);
        }
        let r = self.pitch - self.h[a].x - self.h[b].x;
        probe(r, &mut z);
        probe(-r, &mut z);
        if GRID >= 32 {
            for e in &f.right.segments {
                for mut dx in [e.lo, e.hi] {
                    dx -= (dx / self.pitch).round() * self.pitch;
                    probe(dx, &mut z);
                }
            }
        }
        let mut stride = step * 0.5;
        while stride > 0.002 {
            let x = z.dx;
            probe(x - stride, &mut z);
            probe(x + stride, &mut z);
            stride *= 0.5;
        }
        // The beam also needs this pair's envelope when checking earlier
        // rows. Keep the already-resolved band alongside its best offset.
        Pair { step: z, band: f }
    }

    fn extend(&mut self, r: &Row, j: usize) -> Option<Row> {
        let mut x = 0.;
        let mut y = self.h[j].y;
        if r.n > 0 {
            let items = &r.items[..r.n];
            if items
                .iter()
                .filter(|v| self.keys[v.k] == self.keys[j])
                .count()
                >= self.cap[j]
            {
                return None;
            }
            let last = items[r.n - 1];
            let step = self.lut[last.k * self.ids.len() + j].step;
            x = last.x + step.dx;
            let mid = 0.5 * (r.left + r.right);
            x -= ((x - mid) / self.pitch).round() * self.pitch;
            y = y.max(last.y + step.dy);
            if y + self.h[j].y > self.table.w + EPS {
                return None;
            }
            for v in items[..r.n - 1].iter().rev() {
                if v.y + self.h[v.k].y <= y - self.h[j].y + EPS {
                    continue;
                }
                let f = &self.lut[v.k * self.ids.len() + j].band;
                y = y.max(v.y + self.need(f, self.h[v.k].x + self.h[j].x, x - v.x));
                if y + self.h[j].y > self.table.w + EPS {
                    return None;
                }
            }
        }
        let mut z = *r;
        z.items[z.n] = Item { x, y, k: j };
        z.n += 1;
        z.sig = z.sig.wrapping_add(self.keys[j]);
        z.left = z.left.min(x - self.h[j].x);
        z.right = z.right.max(x + self.h[j].x);
        z.high = z.high.max(y + self.h[j].y);
        z.area += self.area[j];
        z.value = z.area / self.pitch
            - y
            - self.h[j].y * 0.24
            - self.phase_weight * (z.right - z.left - self.pitch)
            + self.noisy * (self.rng.random() - 0.5);
        Some(z)
    }

    fn run(&mut self, width: usize, s: &Search) -> Vec<Row> {
        let n = self.ids.len();
        if n == 0 || n > 128 || self.pitch <= 0. {
            return Vec::new();
        }
        self.lut.reserve(n * n);
        for a in 0..n {
            if s.expired() {
                return Vec::new();
            }
            for b in 0..n {
                self.lut.push(self.best(a, b));
            }
        }
        let mut beam = vec![Row::empty()];
        let mut candidates = Vec::new();
        let mut order = Vec::new();
        let mut found = Vec::new();
        let mut seen = HashSet::new();
        for q in 0..DEPTH {
            if beam.is_empty() || s.expired() {
                break;
            }
            candidates.clear();
            order.clear();
            for b in &beam {
                for j in 0..n {
                    if let Some(z) = self.extend(b, j) {
                        order.push((z.value, candidates.len()));
                        candidates.push(z);
                    }
                }
            }
            // Keep one candidate per histogram and terminal piece in the beam.
            rank(&mut order);
            beam.clear();
            seen.clear();
            for &(_, i) in &order {
                let z = &candidates[i];
                if seen.insert(z.sig ^ ((z.items[q].k + 1) as u64 * 0x7fff_ffff)) {
                    beam.push(*z);
                }
                if beam.len() >= width {
                    break;
                }
            }
            // Choose a compact representative of each histogram for placement.
            for (score, i) in &mut order {
                let z = &candidates[*i];
                *score = z.area / self.pitch - 0.11 * (z.right - z.left);
            }
            rank(&mut order);
            seen.clear();
            for &(_, i) in &order {
                let z = &candidates[i];
                if seen.insert(z.sig) {
                    found.push(*z);
                }
                if seen.len() >= KEEP {
                    break;
                }
            }
        }
        found
    }
}

struct Cell {
    pieces: Layout,
    area: f64,
    pitch: f64,
    span: f64,
    high: f64,
    counts: Vec<(usize, usize)>,
}

impl Cell {
    // Shift each piece by an integer number of pitches to minimise the span
    // of a finite cut through this periodic arrangement.
    fn cut(&mut self) {
        let mut best = self.pieces.clone();
        let mut temp = best.clone();
        for z in &self.pieces {
            let u = z.start();
            let (mut lo, mut hi) = (INF, -INF);
            for (out, &piece) in temp.iter_mut().zip(&self.pieces) {
                let mut p = piece;
                p.p.x -= ((p.start() - u + EPS) / self.pitch).floor() * self.pitch;
                lo = lo.min(p.start());
                hi = hi.max(p.end());
                *out = p;
            }
            if hi - lo < self.span - EPS {
                best.clone_from(&temp);
                self.span = hi - lo;
                for b in &mut best {
                    b.p.x -= lo;
                }
            }
        }
        self.pieces = best;
    }
}

fn anchor(s: &mut Search, a: &mut [Placed], ids: &[usize], style: usize) -> bool {
    let mut data = Vec::with_capacity(4 * ids.len());
    let mut xyz = Vec::with_capacity(3 * ids.len());
    for &j in ids {
        let p = a[j];
        data.extend_from_slice(&[(p.id / 2) as i32, s.spec[j].turn, 0, -1]);
        xyz.extend_from_slice(&[
            p.start(),
            p.p.y - p.half.y,
            if p.id & 1 != 0 { 180. } else { 0. },
        ]);
    }
    let left = s
        .deadline
        .saturating_duration_since(Instant::now())
        .as_secs_f64();
    if left <= 0. {
        return false;
    }
    let mut sub = Search::new(s.table, &data, Some(&xyz), s.rng.next_u64(), left);
    let mut b = sub.input.clone();
    if !sub.feasible(&b, EPS) {
        b = reconcile(&mut sub, b, 3);
        if b.is_empty() {
            return false;
        }
    }
    if style != 0 {
        let reverse = style >= 2 && sub.pick(2) != 0;
        compress_axis(&mut sub, &mut b, false, reverse);
    }
    if style >= 2 {
        let reverse = style >= 3 && sub.pick(2) != 0;
        compress_axis(&mut sub, &mut b, true, reverse);
        compress_axis(&mut sub, &mut b, false, false);
    }
    if !sub.feasible(&b, EPS) {
        return false;
    }
    for (&i, p) in ids.iter().zip(b) {
        a[i] = p;
    }
    s.evals += sub.evals;
    true
}

pub(crate) fn row_layout(s: &mut Search, levels: usize) -> Layout {
    if !(4..=800).contains(&s.n) || s.expired() {
        return Vec::new();
    }
    let lib = &s.table.shapes[0];
    let grouped = s.spec.iter().any(|v| v.group >= 0);
    let phase0 = if grouped { s.pick(2) } else { 0 };
    let mut available = vec![Vec::new(); if grouped { lib.len() } else { lib.len() / 2 }];
    let mut totals = vec![0; lib.len() / 2];
    let mut shapes = Vec::new();
    let (mut max_area, mut max_width) = (0., 0.);
    let mut fixed = false;
    for (i, a) in s.spec.iter().enumerate() {
        if a.locked || a.turn == 1 || (grouped && (a.group < 0 || a.turn >= 0)) {
            return Vec::new();
        }
        fixed |= a.turn == 0;
        let k = a.shape / 2;
        if totals[k] == 0 {
            shapes.push(k);
        }
        totals[k] += 1;
        let slot = if grouped {
            2 * k + ((a.group as usize + phase0) & 1)
        } else {
            k
        };
        available[slot].push(i);
        if lib[a.shape].area > max_area {
            max_area = lib[a.shape].area;
            max_width = lib[a.shape].half.x * 2.;
        }
    }
    let (mut threshold, mut relative) = (0.35, 0.61);
    if s.pick(3) == 0 {
        threshold = 0.23 + 0.38 * s.random();
        relative = 0.48 + 0.30 * s.random();
    }
    let mut kinds = Vec::new();
    let mut periods = Vec::new();
    for k in shapes {
        let b = &lib[2 * k];
        if b.area < threshold * max_area || 2. * b.half.x < relative * max_width {
            continue;
        }
        kinds.push((k, totals[k]));
        periods.push(b.half.x.max(s.table.get(2 * k, 2 * k, false).hi(0.)));
    }
    if kinds.is_empty() || kinds.len() > 24 {
        return Vec::new();
    }
    periods.sort_unstable_by(f64::total_cmp);
    periods.dedup();
    if periods.len() > 5 {
        let last = periods.pop().unwrap();
        s.rng.shuffle(&mut periods);
        periods.truncate(4);
        periods.push(last);
    }
    let phase = 0.004 + 0.062 * s.random();
    let noise = 12. * s.random();
    let beam = levels.clamp(32, 144);
    let mut cells = Vec::new();
    for pitch in periods {
        if s.expired() {
            break;
        }
        let mut belt = Run::new(
            s.table,
            pitch,
            &kinds,
            fixed,
            s.rng.next_u64(),
            phase,
            noise,
        );
        for z in belt.run(beam, s) {
            if z.area < 0.51 * pitch * s.w {
                continue;
            }
            let mut pieces = Layout::with_capacity(z.n);
            let mut counts = BTreeMap::new();
            for e in &z.items[..z.n] {
                let id = belt.ids[e.k];
                pieces.push(Placed {
                    p: V::new(e.x - z.left, e.y),
                    half: belt.h[e.k],
                    id,
                });
                *counts.entry(if grouped { id } else { id / 2 }).or_insert(0) += 1;
            }
            cells.push(Cell {
                pieces,
                area: z.area,
                pitch,
                span: z.right - z.left,
                high: z.high,
                counts: counts.into_iter().collect(),
            });
        }
    }
    if cells.is_empty() || s.expired() {
        return Vec::new();
    }

    // Select complete repeated columns without exceeding any item count.
    let mut chosen = Vec::new();
    let variant = s.pick(3);
    let floor = if variant != 0 {
        0.72 + 0.11 * s.random()
    } else {
        0.56 + 0.18 * s.random()
    };
    let penalty = 0.05 + 0.40 * s.random();
    let mut remaining: Vec<_> = available.iter().map(Vec::len).collect();
    for round in 0..24 {
        let mut best = if round != 0 { floor } else { 0. };
        let mut win = None;
        for (i, c) in cells.iter().enumerate() {
            let mut copies = s.n;
            for &(j, n) in &c.counts {
                copies = copies.min(remaining[j] / n);
            }
            if copies == 0 {
                continue;
            }
            let mut score =
                c.area / (s.w * (c.pitch + penalty * (c.span - c.pitch) / copies as f64));
            if variant == 2 {
                score *= 0.97 + 0.05 * s.random();
            }
            if score > best {
                best = score;
                win = Some((i, copies));
            }
        }
        let Some((i, count)) = win else { break };
        for &(j, n) in &cells[i].counts {
            remaining[j] -= n * count;
        }
        chosen.push((i, count));
    }
    if chosen.is_empty() {
        return Vec::new();
    }
    let mode = s.pick(4);
    if mode != 0 {
        s.rng.shuffle(&mut chosen);
    }
    let mut layout = s.input.clone();
    let mut pinned = Vec::new();
    let mut start = 0.;
    for (i, copies) in chosen {
        let c = &mut cells[i];
        if mode >= 2 {
            c.cut();
        }
        let flip = !grouped && !fixed && mode != 0 && s.pick(2) != 0;
        let dy = if mode != 0 {
            (s.w - c.high) * s.random()
        } else {
            0.
        };
        let len = c.span + (copies - 1) as f64 * c.pitch;
        for q in 0..copies {
            for &piece in &c.pieces {
                let mut b = piece;
                let slots = &mut available[if grouped { b.id } else { b.id / 2 }];
                let Some(j) = slots.pop() else {
                    return Vec::new();
                };
                b.p.x += q as f64 * c.pitch;
                b.p.y += dy;
                if flip {
                    b.p = V::new(len - b.p.x, s.w - b.p.y);
                    b.id ^= 1;
                }
                b.p.x += start;
                layout[j] = b;
                pinned.push(j);
            }
        }
        start += len;
    }
    let anchor_style = s.pick(4);
    if !anchor(s, &mut layout, &pinned, anchor_style) || s.expired() {
        return Vec::new();
    }
    let mut todo: Vec<_> = available.into_iter().flatten().collect();
    let style = (s.pick(6) % 5) as i32;
    let noise_scale = if style == 4 { s.random() * 0.44 } else { 0. };
    let mut key = vec![0.; s.n];
    for &i in &todo {
        let h = layout[i].half;
        let area = lib[layout[i].id].area;
        let a = match style {
            1 => h.x * h.y,
            2 => h.x * h.y.sqrt(),
            3 => h.x.max(h.y) * area.sqrt(),
            _ => area,
        };
        key[i] = a * (1. + noise_scale * (s.random() - 0.5));
    }
    todo.sort_by(|&i, &j| key[j].partial_cmp(&key[i]).unwrap());
    Insertion::new().fill(s, &mut layout, &todo, style, levels.clamp(28, 96));
    layout
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dense_rank_preserves_reference_tie_order() {
        let mut order: Vec<_> = (0..17).map(|i| (0.5, i)).collect();
        rank(&mut order);
        assert_eq!(
            order.iter().map(|x| x.1).collect::<Vec<_>>(),
            [8, 16, 15, 14, 13, 12, 11, 10, 9, 0, 7, 6, 5, 4, 3, 2, 1]
        );
    }

    #[test]
    fn repeated_columns_respect_piece_counts_and_turn_constraints() {
        let mut table = Tables::new(20.);
        table.add(&[
            V::new(0., 0.),
            V::new(10., 0.),
            V::new(10., 10.),
            V::new(0., 10.),
        ]);
        for (turn, grouped) in [(0, false), (-1, false), (-1, true)] {
            let data: Vec<i32> = (0..8)
                .flat_map(|i| [0, turn, 0, if grouped { i / 2 } else { -1 }])
                .collect();
            let mut s = Search::new(&table, &data, None, 303, 2.);
            let layout = row_layout(&mut s, 40);
            assert_eq!(layout.len(), 8);
            assert!(s.feasible(&layout, EPS));
            assert!((Search::length(&layout) - 40.).abs() <= EPS);
        }
    }
}
