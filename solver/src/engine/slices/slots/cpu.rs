//! CPU execution of the same slot batches as cuda/slots.cu.
//! Keep the 256 local winners before charging for fragments and enclosed voids.
use super::Slots;
use std::time::{Duration, Instant};

type Gap = [i32; 2];

#[derive(Clone, Copy)]
struct Slab {
    row: usize,
    left: Gap,
    right: Option<Gap>,
}

fn start(row: &[Gap], [l, r]: Gap, x: i32) -> i32 {
    let Some(&[a, b]) = row.last() else {
        return 65535;
    };
    if x + r > b {
        return 65535;
    }
    if x + l >= a {
        return x;
    }
    let k = row.partition_point(|g| g[1] < x + r);
    row[k..]
        .iter()
        .find(|g| g[1] - g[0] >= r - l)
        .map_or(65535, |g| x.max(g[0] - l))
}

fn cut(row: &mut Vec<Gap>, [l, r]: Gap, x: i32, cap: usize) -> Option<()> {
    let (l, r) = (x + l, x + r);
    let k = row.partition_point(|g| g[1] < r);
    let [a, b] = *row.get(k)?;
    if l < a || r > b {
        return None;
    }
    if l > a && r < b && row.len() < cap {
        row[k][1] = l;
        row.insert(k + 1, [r, b]);
    } else if l > a && l - a >= b - r {
        row[k][1] = l;
    } else if r < b {
        row[k][0] = r;
    } else {
        row.remove(k);
    }
    Some(())
}

fn waste(x: i32) -> i32 {
    let d = (x.max(0) + 2) / 4;
    4 * d * 9216 / (9216 + d * d)
}

fn charge(rule: usize, width: i32, gaps: &[Vec<Gap>], mask: &[Slab], x: i32, y: usize) -> i32 {
    if rule == 0 {
        return 0;
    }
    let (mut fragments, mut voids) = (0, 0);
    for i in 0..8 {
        let s = mask[(2 * i + 1) * mask.len() / 16];
        let [l, r] = s
            .right
            .filter(|[a, b]| b - a > s.left[1] - s.left[0])
            .unwrap_or(s.left);
        let row = &gaps[y + s.row];
        let [a, b] = row[row.partition_point(|g| g[1] < x + r)];
        let left = x + l - a;
        fragments += waste(left) + waste(b - x - r) - waste(b - a);
        voids += (if b == width { left } else { l - r }).clamp(-1100, 1100);
    }
    match rule {
        1 => (40 * fragments).max(0),
        2 => 14 * voids,
        _ => 9 * voids + 26 * fragments,
    }
}

impl Slots {
    fn profiles(&self, open: bool) -> Option<Vec<Vec<Slab>>> {
        self.forms
            .iter()
            .map(|f| {
                let begin = f.start as usize;
                let end = begin.checked_add(f.height as usize)?;
                let spans = self.spans.get(begin..end)?;
                if spans.is_empty() {
                    return None;
                }
                spans
                    .iter()
                    .enumerate()
                    .map(|(i, &[l, r, y, offset])| {
                        if l >= r || i32::from(r) > f.width || i32::from(y) >= f.height {
                            return None;
                        }
                        let mut s = Slab {
                            row: y as usize,
                            left: [l.into(), r.into()],
                            right: None,
                        };
                        if open && offset != 0 {
                            let &[a, b, dy, _] = self.spans.get(begin + i + offset as usize)?;
                            if !(l < a && a < b && b < r && y == dy) {
                                return None;
                            }
                            s.left[1] = a.into();
                            s.right = Some([b.into(), r.into()]);
                        }
                        Some(s)
                    })
                    .collect()
            })
            .collect()
    }

    fn fill(
        &self,
        lane: usize,
        masks: &[Vec<Slab>],
        out: &mut [[u16; 4]],
        until: Instant,
    ) -> Option<()> {
        let p = &self.params;
        let (rows, cap) = (p.rows as usize, p.capacity as usize);
        let offset = usize::from(lane < p.solid as usize) * rows;
        let mut gaps = Vec::with_capacity(rows);
        for y in 0..rows {
            let count = self.len[offset + y] as usize;
            if count > cap {
                return None;
            }
            gaps.push(
                (0..count)
                    .map(|j| self.initial[offset * cap + j * rows + y].map(i32::from))
                    .collect::<Vec<_>>(),
            );
        }
        let order = &self.order[lane * out.len()..][..out.len()];
        let mut lower = vec![(0, false); rows * p.rotations as usize];
        let mut previous = (0, 0, 0, 0);
        let mut saturated = false;
        for (k, q) in order.iter().enumerate() {
            if Instant::now() >= until {
                return None;
            }
            let reuse = k > 0 && q.first == order[k - 1].first && q.count == order[k - 1].count;
            let mut winners = [(i32::MAX, 0usize, 0); 256];
            for a in 0..q.count as usize {
                let index = q.first as usize + a;
                let f = &self.forms[index];
                let mask = &masks[index];
                if mask.len() > rows {
                    continue;
                }
                for y in 0..=rows - mask.len() {
                    if y % 128 == 0 && Instant::now() >= until {
                        return None;
                    }
                    let j = a * rows + y;
                    let best = &mut winners[j % 256];
                    let cost = f.width * 256 + i32::from(q.slope) * y as i32;
                    let bound = (p.width - f.width).min((best.0 - cost) / 256);
                    let (mut x, valid) = if reuse { lower[j] } else { (0, false) };
                    // Reuse the previous fit only if the new cut could not invalidate it.
                    // At capacity a row may discard a gap even outside the cut.
                    let (x0, x1, y0, y1) = previous;
                    let disjoint = y >= y1
                        || y + mask.len() <= y0
                        || (!saturated && (x >= x1 || x + f.width <= x0));
                    let mut checked = if valid && disjoint { mask.len() } else { 0 };
                    let mut probe = 0;
                    for _ in 0..8192 {
                        if x > bound || checked == mask.len() {
                            break;
                        }
                        let s = mask[probe];
                        let row = &gaps[y + s.row];
                        let mut next = start(row, s.left, x);
                        if let Some(right) = s.right {
                            next = next.max(start(row, right, x));
                            if next != x {
                                x = next;
                                checked = 0;
                                continue;
                            }
                        }
                        if next != x {
                            checked = 0;
                        }
                        x = next;
                        checked += 1;
                        probe += 1;
                        if probe == mask.len() {
                            probe = 0;
                        }
                    }
                    lower[j] = (x, checked == mask.len());
                    if checked == mask.len() && x <= bound {
                        *best = (*best).min((cost + 256 * x, j, x));
                    }
                }
            }
            let (_, j, x) = winners
                .into_iter()
                .filter(|w| w.0 != i32::MAX)
                .map(|(cost, j, x)| {
                    let mask = &masks[q.first as usize + j / rows];
                    (
                        cost + charge(lane % 4, p.width, &gaps, mask, x, j % rows),
                        j,
                        x,
                    )
                })
                .min()?;
            let y = j % rows;
            let idx = q.first as usize + j / rows;
            previous = (x, x + self.forms[idx].width, y, y + masks[idx].len());
            saturated = false;
            for s in &masks[idx] {
                let row = &mut gaps[y + s.row];
                saturated |= row.len() + usize::from(s.right.is_some()) >= cap;
                if let Some(right) = s.right {
                    if row.len() + 2 > cap && cut(row, [s.left[0], right[1]], x, cap).is_some() {
                        continue;
                    }
                    cut(row, s.left, x, cap)?;
                    cut(row, right, x, cap)?;
                } else {
                    cut(row, s.left, x, cap)?;
                }
            }
            out[k] = [x as u16, y as u16, idx as u16 + 1, q.kind];
        }
        Some(())
    }

    pub(super) fn run_cpu(&self, until: Instant, threads: usize) -> Option<Vec<[u16; 4]>> {
        let start = Instant::now();
        let stop = until
            .checked_sub(Duration::from_millis(150))?
            .min(start + Duration::from_millis(2700));
        let solid = self.profiles(false)?;
        let open = self.profiles(true)?;
        let n = self.params.objects as usize;
        let split = self.params.solid as usize;
        let mut result = vec![[0; 4]; self.order.len()];
        let mut jobs = result.chunks_exact_mut(n).enumerate().collect::<Vec<_>>();
        // A single worker should still try both projections under a short deadline.
        if threads == 1 && split * 2 == jobs.len() {
            jobs.sort_by_key(|(i, _)| (i % split, i / split));
        }
        crate::cpu_trials(&mut jobs, threads, |_, (lane, out)| {
            if Instant::now() < stop {
                self.fill(*lane, if *lane < split { &solid } else { &open }, out, stop);
            }
        });
        let done = jobs.iter().filter(|(_, out)| out[n - 1][2] != 0).count();
        log::info!(
            "[SLOT-CPU] parts={n} complete={done}/{} ms={:.1}",
            jobs.len(),
            start.elapsed().as_secs_f32() * 1000.
        );
        Some(result)
    }
}
