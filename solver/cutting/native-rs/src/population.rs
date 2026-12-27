//! Fixed-point population decoder. X is in 1/2048 mm, y in fabric-width / rows.
//! Keep the grid and launch ABI in sync with native/population/grid.hpp.

use crate::profile::Tables;
use std::ptr::NonNull;
use std::time::Instant;

mod abi;
#[cfg(test)]
mod tests;

const SCALE: f64 = 2048.;
const MAX_ITEMS: usize = 768;
const MAX_ROWS: i32 = 512;

#[repr(C)]
#[derive(Clone, Copy)]
struct Rect {
    width: i32,
    height: i32,
}

#[derive(Clone, Copy, Default, Debug, PartialEq)]
struct Placed {
    left: i32,
    right: i32,
    row: i32,
    id: usize,
}

struct Table {
    // The Python Population retains Native and serializes use. Do not borrow
    // the native table across calls, since other searches share its cache.
    native: NonNull<Tables>,
    rows: i32,
    boxes: Vec<Rect>,
    bands: Vec<i32>,
    // A 256-bit mask per orientation. A partial prepare must never let the
    // decoder mistake a zero-initialized band for collision-free space.
    ready: Vec<[u64; 4]>,
    profiles: i32,
}

impl Table {
    fn new(src: &Tables, rows: i32) -> Option<Self> {
        let forms = src.shapes[0].len();
        if !(32..=MAX_ROWS).contains(&rows)
            || rows % 32 != 0
            || !(2..=256).contains(&forms)
            || src.w > 20_000.
            || forms * forms * rows as usize > 1 << 24
        {
            return None;
        }
        let mut boxes = Vec::with_capacity(forms);
        for shape in &src.shapes[0] {
            let h = shape.half;
            if 2. * h.x > 50_000. || 2. * h.y > src.w + 1e-9 {
                return None;
            }
            let height = ((2. * h.y * rows as f64 / src.w - 1e-10).ceil() as i32).max(1);
            if height > rows {
                return None;
            }
            boxes.push(Rect {
                width: (2. * h.x * SCALE).ceil() as i32,
                height,
            });
        }
        let pairs = forms * forms;
        Some(Self {
            native: NonNull::from(src),
            rows,
            boxes,
            bands: vec![0; pairs * 4 * rows as usize],
            ready: vec![[0; 4]; forms],
            profiles: 0,
        })
    }

    // Each ordered pair has 2*rows lower bounds followed by 2*rows upper
    // bounds. The middle of each half corresponds to zero displacement.
    #[inline]
    fn offset(&self, prior: usize, next: usize, shift: i32) -> usize {
        (prior * self.boxes.len() + next) * 4 * self.rows as usize + (self.rows + shift) as usize
    }

    /// The originating Tables must still be alive and exclusively in use by this worker.
    unsafe fn prepare(&mut self, ids: &[i32], angles: &[i32], seconds: f64) -> i32 {
        let start = Instant::now();
        let forms = self.boxes.len();
        let mut active = Vec::with_capacity(forms);
        let mut seen = [false; 256];
        let mut length = 0i64;
        for (&source, &angle) in ids.iter().zip(angles) {
            if source as usize >= forms / 2 || !(-1..=1).contains(&angle) {
                return -1;
            }
            let base = 2 * source as usize;
            length += i64::from(self.boxes[base].width);
            for turn in 0..=1 {
                if angle >= 0 && angle != turn {
                    continue;
                }
                let id = base + turn as usize;
                if !seen[id] {
                    seen[id] = true;
                    active.push(id);
                }
            }
        }
        if length > i64::from(i32::MAX / 2) || seconds.is_nan() {
            return -1;
        }

        let native = unsafe { self.native.as_ref() };
        let shapes = &native.shapes[0];
        for &i in &active {
            for &j in &active {
                let bit = 1u64 << (j % 64);
                if self.ready[i][j / 64] & bit != 0 {
                    continue;
                }
                // Preserve completed pairs on timeout. The global profile
                // count is also the CUDA cache generation.
                if self.profiles & 31 == 0
                    && seconds >= 0.
                    && start.elapsed().as_secs_f64() >= seconds
                {
                    return 0;
                }
                let f = native.get(i, j, false);
                let (a, b) = (shapes[i].half, shapes[j].half);
                for d in 1 - self.boxes[j].height..self.boxes[i].height {
                    let dy = d as f64 * native.w / self.rows as f64 + b.y - a.y;
                    if dy.abs() >= a.y + b.y - 1e-9 {
                        continue;
                    }
                    // Keep exact bounding-box contacts feasible.
                    let lo = ((f.lo(dy) + a.x - b.x) * SCALE - 1e-5).floor() as i32;
                    let hi = ((f.hi(dy) + a.x - b.x) * SCALE + 1e-5).ceil() as i32;
                    let k = self.offset(i, j, d);
                    self.bands[k] = lo.max(-self.boxes[j].width);
                    self.bands[k + 2 * self.rows as usize] = hi.min(self.boxes[i].width);
                }
                self.ready[i][j / 64] |= bit;
                self.profiles += 1;
            }
        }
        self.profiles
    }

    // A jump may cross an earlier interval that was still ahead of x.
    // Revisit just the pending obstacles in that case.
    fn leftmost(&self, prior: &[Placed], id: usize, row: i32, mut x: i32) -> i32 {
        let width = self.boxes[id].width;
        let mut restart = prior.len();
        let mut frontier = i32::MAX;
        let mut i = 0;
        while i < prior.len() {
            let q = prior[i];
            i += 1;
            if x + width <= q.left {
                break;
            }
            if x >= q.right {
                continue;
            }
            let k = self.offset(q.id, id, row - q.row);
            let high = q.left + self.bands[k + 2 * self.rows as usize];
            if x >= high {
                continue;
            }
            let low = q.left + self.bands[k];
            if x <= low {
                frontier = frontier.min(low);
                restart = restart.min(i - 1);
            } else {
                x = high;
                if x > frontier {
                    i = restart;
                    restart = prior.len();
                    frontier = i32::MAX;
                }
            }
        }
        x
    }

    fn evaluate(&self, prior: &[Placed], id: usize, pitch: i32, turn: u64) -> u64 {
        // Dispatch once per orientation, outside the obstacle loop.
        #[cfg(all(feature = "population-avx2", target_arch = "x86_64"))]
        if std::is_x86_feature_detected!("avx2") {
            // SAFETY: CPU and OS support AVX2.
            return unsafe { self.evaluate_avx2(prior, id, pitch, turn) };
        }
        self.evaluate_with(prior, id, pitch, turn, sweep_scalar)
    }

    #[cfg(all(feature = "population-avx2", target_arch = "x86_64"))]
    #[target_feature(enable = "avx2")]
    unsafe fn evaluate_avx2(&self, prior: &[Placed], id: usize, pitch: i32, turn: u64) -> u64 {
        self.evaluate_with(prior, id, pitch, turn, |low, high, x, frontier, left| {
            // SAFETY: evaluate_avx2 requires the same target feature.
            unsafe { sweep_avx2(low, high, x, frontier, left) }
        })
    }

    #[inline(always)]
    fn evaluate_with(
        &self,
        prior: &[Placed],
        id: usize,
        pitch: i32,
        turn: u64,
        sweep: impl Fn(&[i32], &[i32], &mut [i32], &mut [i32], i32),
    ) -> u64 {
        let height = self.boxes[id].height;
        let top = self.rows - height;
        let mut x = [0; MAX_ROWS as usize];
        let mut frontier = [i32::MAX; MAX_ROWS as usize];
        for q in prior {
            let start = (q.row + 1 - height).max(0) as usize;
            let end = (q.row + self.boxes[q.id].height).min(top + 1) as usize;
            let k = self.offset(q.id, id, start as i32 - q.row);
            let h = k + 2 * self.rows as usize;
            let n = end - start;
            let low = &self.bands[k..k + n];
            let high = &self.bands[h..h + n];
            sweep(
                low,
                high,
                &mut x[start..end],
                &mut frontier[start..end],
                q.left,
            );
        }
        let mut best = u64::MAX;
        for row in 0..=top {
            let mut u = x[row as usize];
            if u > frontier[row as usize] {
                u = self.leftmost(prior, id, row, u);
            }
            best = best.min(key(u, pitch, row, top, turn));
        }
        best
    }

    fn insert(&self, prior: &mut [Placed], id: usize, pitch: i32, both: bool) -> Placed {
        let k = prior.len() - 1;
        let mut best = self.evaluate(&prior[..k], id, pitch, 0);
        if both {
            best = best.min(self.evaluate(&prior[..k], id ^ 1, pitch, 1));
        }
        let rect = self.boxes[id];
        let q = decode(best, self.rows - rect.height, pitch, id, rect.width);
        let j = prior[..k].partition_point(|old| old.left <= q.left);
        prior.copy_within(j..k, j + 1);
        prior[j] = q;
        q
    }
}

#[inline]
fn sweep_scalar(low: &[i32], high: &[i32], x: &mut [i32], frontier: &mut [i32], left: i32) {
    for r in 0..low.len() {
        let lo = low[r] + left;
        let hi = high[r] + left;
        let a = x[r];
        frontier[r] = frontier[r].min(if a <= lo { lo } else { i32::MAX });
        x[r] = if a > lo { a.max(hi) } else { a };
    }
}

#[cfg(all(feature = "population-avx2", target_arch = "x86_64"))]
#[target_feature(enable = "avx2")]
#[inline]
unsafe fn sweep_avx2(low: &[i32], high: &[i32], x: &mut [i32], frontier: &mut [i32], left: i32) {
    use std::arch::x86_64::*;

    let (lo, lo_tail) = low.as_chunks::<8>();
    let (hi, hi_tail) = high.as_chunks::<8>();
    let (pos, x_tail) = x.as_chunks_mut::<8>();
    let (pending, f_tail) = frontier.as_chunks_mut::<8>();
    let offset = _mm256_set1_epi32(left);
    for (((l, h), a), f) in lo.iter().zip(hi).zip(pos).zip(pending) {
        // SAFETY: each chunk contains exactly 32 bytes. The mutable chunks
        // are disjoint and loadu/storeu do not require 32-byte alignment.
        // ABI length limits and clipped bands keep the signed sums in range.
        unsafe {
            let lower = _mm256_add_epi32(_mm256_loadu_si256(l.as_ptr().cast()), offset);
            let upper = _mm256_add_epi32(_mm256_loadu_si256(h.as_ptr().cast()), offset);
            let old = _mm256_loadu_si256(a.as_ptr().cast());
            let bound = _mm256_loadu_si256(f.as_ptr().cast());
            // Exact contact (old == lower) stays pending, not blocked.
            let past = _mm256_cmpgt_epi32(old, lower);
            let next = _mm256_blendv_epi8(old, _mm256_max_epi32(old, upper), past);
            let limit = _mm256_blendv_epi8(_mm256_min_epi32(bound, lower), bound, past);
            _mm256_storeu_si256(a.as_mut_ptr().cast(), next);
            _mm256_storeu_si256(f.as_mut_ptr().cast(), limit);
        }
    }
    sweep_scalar(lo_tail, hi_tail, x_tail, f_tail, left);
}

// The high bits encode the score. Equal scores prefer the nearest row on
// the requested side, then the original orientation.
#[inline]
fn key(x: i32, pitch: i32, row: i32, top: i32, turn: u64) -> u64 {
    let side = if pitch >= 0 { row } else { top - row };
    let score = x + pitch.abs() * side;
    ((score as u64) << 16) | ((side as u64) << 1) | turn
}

#[inline]
fn decode(best: u64, top: i32, pitch: i32, id: usize, width: i32) -> Placed {
    let side = ((best & 65535) >> 1) as i32;
    let row = if pitch >= 0 { side } else { top - side };
    let left = (best >> 16) as i32 - pitch.abs() * side;
    Placed {
        left,
        right: left + width,
        row,
        id: id ^ (best as usize & 1),
    }
}
