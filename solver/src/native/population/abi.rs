//! CPU decoder called by population.py. Handles must stay live and serialized.
//! The output buffer must be disjoint from the contiguous int32 input arrays.

use super::{Placed, Table, Tables, MAX_ITEMS};
use crate::ffi::guard;
use std::mem::{size_of, MaybeUninit};
use std::{ptr, slice};

struct Batch {
    n: i32,
    count: i32,
    both: i32,
    ids: *const i32,
    order: *const i32,
    pitch: *const i32,
    poses: *mut i32,
}

fn valid<T>(p: *const T, len: usize) -> bool {
    // All counts are bounded before use. The caller guarantees the allocation.
    !p.is_null() && p.is_aligned() && (p as usize).checked_add(len * size_of::<T>()).is_some()
}

/// Native must remain alive and stationary until pop_destroy.
#[no_mangle]
pub(super) unsafe extern "C" fn pop_create(native: *const Tables, rows: i32) -> *mut Table {
    if !valid(native, 1) {
        return ptr::null_mut();
    }
    guard(ptr::null_mut(), || {
        Table::new(unsafe { &*native }, rows)
            .map(|t| Box::into_raw(Box::new(t)))
            .unwrap_or(ptr::null_mut())
    })
}

/// Release a live population exactly once. The caller still owns Native.
#[no_mangle]
pub(super) unsafe extern "C" fn pop_destroy(raw: *mut Table) {
    if valid(raw, 1) {
        guard((), || unsafe { drop(Box::from_raw(raw)) });
    }
}

/// ids and angles each hold n entries.
#[no_mangle]
pub(super) unsafe extern "C" fn pop_prepare(
    raw: *mut Table,
    n: i32,
    ids: *const i32,
    angles: *const i32,
    seconds: f64,
) -> i32 {
    if !valid(raw, 1)
        || !(1..=MAX_ITEMS as i32).contains(&n)
        || !valid(ids, n as usize)
        || !valid(angles, n as usize)
    {
        return -1;
    }
    guard(-1, || unsafe {
        (*raw).prepare(
            slice::from_raw_parts(ids, n as usize),
            slice::from_raw_parts(angles, n as usize),
            seconds,
        )
    })
}

// ids[n], order[count*n], pitch[count], poses[count*n][2], frozen[count].
// Only the frozen prefix of each lane has initialized coordinates.
unsafe fn run(raw: *const Table, b: Batch, frozen: *const i32) -> i32 {
    if !valid(raw, 1) || !(1..=MAX_ITEMS as i32).contains(&b.n) || !(1..=4096).contains(&b.count) {
        return -1;
    }
    let n = b.n as usize;
    let count = b.count as usize;
    let total = n * count;
    if !valid(b.poses, 2 * total) {
        return -1;
    }
    let output = b.poses as usize;
    let end = output + 2 * total * size_of::<i32>();
    let input = |p: *const i32, len| {
        valid(p, len) && (p as usize >= end || p as usize + len * size_of::<i32>() <= output)
    };
    if !input(b.ids, n)
        || !input(b.order, total)
        || !input(b.pitch, count)
        || !input(frozen, count)
    {
        return -1;
    }

    let table = unsafe { &*raw };
    let ids = unsafe { slice::from_raw_parts(b.ids, n) };
    let order = unsafe { slice::from_raw_parts(b.order, total) };
    let pitch = unsafe { slice::from_raw_parts(b.pitch, count) };
    let frozen = unsafe { slice::from_raw_parts(frozen, count) };
    let mut bound = 0i64;
    for &id in ids {
        if id as usize >= table.boxes.len() / 2 {
            return -1;
        }
        bound += i64::from(table.boxes[2 * id as usize].width);
    }
    // Even with a frozen offset of INT_MAX/4 and 511 rows of pitch at
    // 1_000_000, this bounds the score, box edges and exclusion limits.
    if bound > i64::from(i32::MAX / 4) {
        return -1;
    }

    let mut seen = [0; MAX_ITEMS];
    let mut required = [0u64; 4];
    for (lane, codes) in order.chunks_exact(n).enumerate() {
        if !(-1_000_000..=1_000_000).contains(&pitch[lane])
            || !(0..=b.n).contains(&frozen[lane])
        {
            return -1;
        }
        for &code in codes {
            if !(0..4 * b.n).contains(&code) || (b.both == 0 && code & 2 != 0) {
                return -1;
            }
            let item = (code >> 2) as usize;
            if seen[item] == lane + 1 {
                return -1;
            }
            seen[item] = lane + 1;
            let base = 2 * ids[item] as usize;
            let mask = if code & 2 != 0 { 3 } else { 1 << (code & 1) };
            required[base / 64] |= (mask as u64) << (base % 64);
        }
    }

    for (word, &bits) in required.iter().enumerate() {
        let mut remaining = bits;
        while remaining != 0 {
            let row = &table.ready[word * 64 + remaining.trailing_zeros() as usize];
            if row
                .iter()
                .zip(required)
                .any(|(have, need)| have & need != need)
            {
                return -1;
            }
            remaining &= remaining - 1;
        }
    }

    let poses =
        unsafe { slice::from_raw_parts_mut(b.poses.cast::<MaybeUninit<[i32; 2]>>(), total) };
    let mut prior = [Placed::default(); MAX_ITEMS];
    for (lane, codes) in order.chunks_exact(n).enumerate() {
        let kept = frozen[lane] as usize;
        let answers = &mut poses[lane * n..(lane + 1) * n];
        for (k, &code) in codes.iter().enumerate() {
            let item = (code >> 2) as usize;
            let id = (2 * ids[item] + (code & 1)) as usize;
            let dst = &mut answers[item];
            if k < kept {
                // The ABI requires the caller to initialize frozen items.
                let [left, encoded] = unsafe { dst.assume_init() };
                let row = encoded >> 1;
                let rect = table.boxes[id];
                if (k > 0 && left < prior[k - 1].left)
                    || !(0..=i32::MAX / 4).contains(&left)
                    || !(0..=table.rows - rect.height).contains(&row)
                    || encoded & 1 != code & 1
                {
                    return -1;
                }
                prior[k] = Placed {
                    left,
                    right: left + rect.width,
                    row,
                    id,
                };
            } else {
                let q = table.insert(&mut prior[..=k], id, pitch[lane], code & 2 != 0);
                dst.write([q.left, (q.row << 1) | (q.id as i32 & 1)]);
            }
        }
    }
    1
}

#[no_mangle]
pub(super) unsafe extern "C" fn repair_batch(
    raw: *const Table,
    n: i32,
    count: i32,
    both: i32,
    ids: *const i32,
    order: *const i32,
    pitch: *const i32,
    poses: *mut i32,
    frozen: *const i32,
) -> i32 {
    let b = Batch {
        n,
        count,
        both,
        ids,
        order,
        pitch,
        poses,
    };
    guard(-1, || unsafe { run(raw, b, frozen) })
}
