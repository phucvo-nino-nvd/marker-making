//! Python ctypes owns the input/output arrays for the duration of each call.
//! The handle and any populations borrowing it belong to a single worker.
use crate::guided::guide;
use crate::improve::neighborhood;
use crate::place::{Insertion, Layout, Search};
use crate::profile::{Tables, EPS, V};
use crate::relax::{polish, reconcile};
use crate::rows::row_layout;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::{ptr, slice};

pub(crate) fn guard<T>(fallback: T, call: impl FnOnce() -> T) -> T {
    catch_unwind(AssertUnwindSafe(call)).unwrap_or(fallback)
}

/// # Safety
/// counts contains n entries. points contains sum(counts) interleaved pairs.
/// Python must call iu_destroy only once, after all populations have closed.
#[no_mangle]
pub unsafe extern "C" fn iu_create(
    width: f64,
    n: i32,
    counts: *const i32,
    points: *const f64,
) -> *mut Tables {
    if n <= 0
        || counts.is_null()
        || points.is_null()
        || !counts.is_aligned()
        || !points.is_aligned()
        || !width.is_finite()
        || width <= 0.0
    {
        return ptr::null_mut();
    }
    guard(ptr::null_mut(), || {
        let mut table = Tables::new(width);
        let mut offset = 0;
        let mut ring = Vec::new();
        for &count in unsafe { slice::from_raw_parts(counts, n as usize) } {
            if count < 3 {
                return ptr::null_mut();
            }
            let len = count as usize * 2;
            let xy = unsafe { slice::from_raw_parts(points.add(offset), len) };
            if !xy.iter().all(|x| x.is_finite()) {
                return ptr::null_mut();
            }
            ring.clear();
            ring.extend(xy.chunks_exact(2).map(|p| V { x: p[0], y: p[1] }));
            table.add(&ring);
            offset += len;
        }
        Box::into_raw(Box::new(table))
    })
}

/// # Safety
/// ptr is null or an unused live iu_create handle with no outstanding borrows.
#[no_mangle]
pub unsafe extern "C" fn iu_destroy(ptr: *mut Tables) {
    if !ptr.is_null() && ptr.is_aligned() {
        unsafe {
            drop(Box::from_raw(ptr));
        }
    }
}

fn search(s: &mut Search, style: i32, levels: i32) -> Layout {
    match style {
        16 => row_layout(s, levels as usize),
        13 => guide(s, s.input.clone(), levels as usize),
        12 | 14 => neighborhood(s, s.input.clone(), levels as usize, style == 14),
        11 => reconcile(s, s.input.clone(), levels),
        10 => polish(s, s.input.clone(), levels),
        _ => {
            let a = Insertion::new().construct(s, style % 10, levels as usize);
            if style >= 20 {
                polish(s, a, style / 10)
            } else {
                a
            }
        }
    }
}

/// # Safety
/// ptr is a live exclusive worker handle. data contains 4*n integers.
/// initial is null or holds 3*n doubles. out and stats are disjoint buffers
/// of at least 3*n and 4 doubles. Only successful calls write outputs.
#[no_mangle]
pub unsafe extern "C" fn iu_search(
    ptr: *mut Tables,
    n: i32,
    data: *const i32,
    initial: *const f64,
    seed: u64,
    style: i32,
    levels: i32,
    seconds: f64,
    out: *mut f64,
    stats: *mut f64,
) -> i32 {
    if ptr.is_null()
        || !ptr.is_aligned()
        || !data.is_aligned()
        || !initial.is_aligned()
        || !out.is_aligned()
        || !stats.is_aligned()
        || n <= 0
        || data.is_null()
        || out.is_null()
        || stats.is_null()
        || levels <= 0
        || style < 0
        || !seconds.is_finite()
        || seconds < 0.0
        || (style == 16 && (!initial.is_null() || n > 600))
        || (style == 13 && n > 2048)
        || ((10..=14).contains(&style) && initial.is_null())
    {
        return -1;
    }
    guard(-1, || {
        let table = unsafe { &*ptr };
        let n = n as usize;
        let data = unsafe { slice::from_raw_parts(data, 4 * n) };
        let poses = (!initial.is_null()).then(|| unsafe { slice::from_raw_parts(initial, 3 * n) });
        if data.chunks_exact(4).any(|item| {
            item[0] < 0
                || item[0] as usize >= table.shapes[0].len() / 2
                || 2.0 * table.shapes[0][2 * item[0] as usize].half.y > table.w + EPS
                || !(-1..=1).contains(&item[1])
                || (item[2] != 0 && poses.is_none())
                || item[3] < -1
                || item[3] >= n as i32
        }) || poses.is_some_and(|p| {
            p.chunks_exact(3)
                .any(|v| !v[0].is_finite() || !v[1].is_finite())
        }) {
            return -1;
        }
        let mut s = Search::new(table, data, poses, seed, seconds);
        let layout = search(&mut s, style, levels);
        if layout.len() != n || !s.feasible(&layout, EPS) {
            return 0;
        }
        for (i, b) in layout.iter().enumerate() {
            let low = b.p - b.half;
            let pose = [low.x, low.y, if b.id & 1 == 0 { 0.0 } else { 180.0 }];
            unsafe {
                ptr::copy_nonoverlapping(pose.as_ptr(), out.add(3 * i), 3);
            }
        }
        let counts = [
            s.probes as f64,
            s.pairs as f64,
            table.cache_len() as f64,
            s.evals as f64,
        ];
        unsafe {
            ptr::copy_nonoverlapping(counts.as_ptr(), stats, counts.len());
        }
        1
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn invalid_requests_leave_output_untouched() {
        let p = [0., 0., 10., 0., 10., 10., 0., 10.];
        let mut out = [-1.; 3];
        let mut stats = [-1.; 4];
        unsafe {
            assert!(iu_create(f64::NAN, 1, &4, p.as_ptr()).is_null());
            assert!(iu_create(10., 1, &2, p.as_ptr()).is_null());
            let t = iu_create(10., 1, &4, p.as_ptr());
            assert!(!t.is_null());
            for (item, style) in [
                ([0, -1, 0, -1], 10),
                ([0, 0, 1, -1], 0),
                ([1, 0, 0, -1], 0),
                ([0, 0, 0, 1], 1),
            ] {
                assert_eq!(
                    iu_search(
                        t,
                        1,
                        item.as_ptr(),
                        ptr::null(),
                        223,
                        style,
                        32,
                        1.,
                        out.as_mut_ptr(),
                        stats.as_mut_ptr()
                    ),
                    -1
                );
            }
            assert_eq!(out, [-1.; 3]);
            assert_eq!(stats, [-1.; 4]);
            iu_destroy(t);
            iu_destroy(ptr::null_mut());
        }
    }
}
