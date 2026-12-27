use super::abi::*;
use super::*;
use crate::profile::V;
use std::ffi::c_void;
use std::mem::{size_of, MaybeUninit};
use std::ptr::{null, null_mut};

const IDS: [i32; 6] = [0, 1, 2, 0, 1, 2];
const ANGLES: [i32; 6] = [-1, -1, 1, -1, 0, 0];
const ORDER: [i32; 18] = [
    2, 7, 9, 15, 16, 20, 9, 14, 16, 20, 6, 3, 16, 2, 20, 9, 7, 14,
];
const PITCH: [i32; 3] = [0, -377, 1729];

fn shapes() -> Tables {
    let mut native = Tables::new(32.);
    let v = V::new;
    native.add(&[v(0., 0.), v(9.25, 0.), v(0., 18.)]);
    native.add(&[
        v(0., 0.),
        v(11., 0.),
        v(11., 4.),
        v(4., 4.),
        v(4., 12.5),
        v(0., 12.5),
    ]);
    native.add(&[v(0., 0.), v(2.5, 0.), v(2.5, 23.125), v(0., 23.125)]);
    native
}

#[test]
fn cpp_batch_and_fragment_coordinates() {
    // Golden output of native/population/repair.cpp at 96 rows, same inputs
    // for all three lanes. Check actual encoded coordinates and orientation.
    let native = shapes();
    unsafe {
        let pop = pop_create(&native, 96);
        assert!(!pop.is_null());
        let prepare = |dt| pop_prepare(pop, 6, IDS.as_ptr(), ANGLES.as_ptr(), dt);
        assert_eq!(prepare(0.), 0);
        assert_eq!(prepare(-1.), 36);
        assert_eq!(prepare(0.), 36);
        let mut out = MaybeUninit::<[i32; 36]>::uninit();
        assert_eq!(
            pop_batch(
                pop,
                6,
                3,
                1,
                IDS.as_ptr(),
                ORDER.as_ptr(),
                PITCH.as_ptr(),
                out.as_mut_ptr().cast(),
                null_mut(),
                None
            ),
            1
        );
        let mut out = out.assume_init();
        assert_eq!(
            out,
            [
                0, 0, 0, 59, 22528, 1, 18308, 85, 27648, 0, 37252, 24, 46175, 85, 32768, 116, 0,
                53, 4901, 85, 5120, 60, 27648, 52, 7794, 1, 36978, 1, 31858, 1, 53718, 1, 0, 0,
                26738, 0,
            ]
        );
        out[..4].copy_from_slice(&[500, 0, 20000, 1]);
        out[16..18].copy_from_slice(&[1512, 1]);
        assert_eq!(
            repair_batch(
                pop,
                6,
                3,
                1,
                IDS.as_ptr(),
                ORDER.as_ptr(),
                PITCH.as_ptr(),
                out.as_mut_ptr(),
                [2, 1, 0].as_ptr()
            ),
            1
        );
        assert_eq!(
            out,
            [
                500, 0, 20000, 1, 10323, 53, 15224, 85, 34168, 76, 56696, 0, 18944, 9, 6632, 32,
                1512, 1, 0, 85, 18944, 116, 41472, 52, 7794, 1, 36978, 1, 31858, 1, 53718, 1, 0, 0,
                26738, 0,
            ]
        );
        pop_destroy(pop);
    }
}

#[test]
fn sweep_matches_scalar_rows_and_turns() {
    let native = shapes();
    for rows in [32, 96, 512] {
        let mut table = Table::new(&native, rows).unwrap();
        assert_eq!(unsafe { table.prepare(&IDS, &ANGLES, -1.) }, 36);
        let mut prior = [Placed::default(); 24];
        for k in 0..prior.len() {
            let id = (k * 5) % 6;
            let pitch = [0, -377, 1729, -1_000_000, 1_000_000][k % 5];
            let rect = table.boxes[id];
            let top = rows - rect.height;
            let mut best = u64::MAX;
            for turn in 0..=1 {
                for row in 0..=top {
                    let x = table.leftmost(&prior[..k], id ^ turn, row, 0);
                    best = best.min(key(x, pitch, row, top, turn as u64));
                }
            }
            let q = table.insert(&mut prior[..=k], id, pitch, true);
            assert_eq!(q, decode(best, top, pitch, id, rect.width));
            assert!(prior[..=k].windows(2).all(|p| p[0].left <= p[1].left));
        }
    }
}

#[cfg(all(feature = "population-avx2", target_arch = "x86_64"))]
#[test]
fn avx2_matches_scalar_signed_rows_and_unaligned_tails() {
    if !std::is_x86_feature_detected!("avx2") {
        return;
    }
    // Leave guard rows on both sides. Include exact contacts, jumps,
    // already cleared obstacles and previously discovered tighter limits.
    const N: usize = MAX_ROWS as usize + 2;
    for left in [-30_000, 0, 80_000_000] {
        let low: [i32; N] = std::array::from_fn(|i| i as i32 * 113 - 27_000);
        let high: [i32; N] = low.map(|v| v + 47);
        let positions: [i32; N] =
            std::array::from_fn(|i| low[i] + left + [-1, 0, 1, 46, 47, 48][i % 6]);
        let limits: [i32; N] = std::array::from_fn(|i| {
            [i32::MAX, i32::MIN, low[i] + left - 1, 0, low[i] + left + 2][i % 5]
        });
        for len in (0..=33).chain([63, 64, 65, 95, 96, 127, 255, 511, 512]) {
            let mut want = (positions, limits);
            let mut got = (positions, limits);
            let r = 1..1 + len;
            let (lo, hi) = (&low[r.clone()], &high[r.clone()]);
            sweep_scalar(lo, hi, &mut want.0[r.clone()], &mut want.1[r.clone()], left);
            // SAFETY: AVX2 runtime check above.
            unsafe { sweep_avx2(lo, hi, &mut got.0[r.clone()], &mut got.1[r], left) };
            assert_eq!(want, got, "left={left}, len={len}");
        }
    }
}

#[test]
fn rejects_bad_inputs_before_use() {
    let native = shapes();
    unsafe {
        assert!(pop_create(null(), 32).is_null());
        for rows in [-32, 0, 31, 33, 544] {
            assert!(pop_create(&native, rows).is_null());
        }
        pop_destroy(null_mut());
        let pop = pop_create(&native, 32);
        let ids = IDS.as_ptr();
        assert_eq!(pop_prepare(pop, 1, ids, null(), 1.), -1);
        assert_eq!(pop_prepare(pop, 1, ids, [2].as_ptr(), 1.), -1);
        assert_eq!(pop_prepare(pop, 1, [-1].as_ptr(), ids, 1.), -1);
        let mut out = [0; 4];
        let run = |order: &[i32; 2], pitch, dest| {
            pop_batch(
                pop,
                2,
                1,
                0,
                ids,
                order.as_ptr(),
                [pitch].as_ptr(),
                dest,
                null_mut(),
                None,
            )
        };
        assert_eq!(run(&[0, 4], 0, out.as_mut_ptr()), -1);
        assert_eq!(pop_prepare(pop, 2, ids, [0, 0].as_ptr(), 0.), 0);
        assert_eq!(run(&[0, 4], 0, out.as_mut_ptr()), -1);
        assert_eq!(pop_prepare(pop, 2, ids, [0, 0].as_ptr(), -1.), 4);
        assert_eq!(run(&[1, 4], 0, out.as_mut_ptr()), -1);
        assert_eq!(pop_prepare(pop, 6, ids, ANGLES.as_ptr(), -1.), 36);
        for codes in [[-1, 4], [0, 8], [0, 1], [0, 6]] {
            assert_eq!(run(&codes, 0, out.as_mut_ptr()), -1);
        }
        assert_eq!(run(&[0, 4], i32::MIN, out.as_mut_ptr()), -1);
        assert_eq!(run(&[0, 4], 0, null_mut()), -1);
        assert_eq!(run(&[0, 4], 0, ids.cast_mut()), -1);
        assert_eq!(run(&[0, 4], 0, out.as_mut_ptr()), 1);
        let repair =
            |dest, keep| repair_batch(pop, 2, 1, 0, ids, [0, 4].as_ptr(), [0].as_ptr(), dest, keep);
        assert_eq!(repair(out.as_mut_ptr(), null()), -1);
        assert_eq!(repair(out.as_mut_ptr(), [3].as_ptr()), -1);
        for mut invalid in [
            [-1, 0, 0, 0],
            [5, 0, 1, 0],
            [0, 1, 0, 0],
            [0, 30, 0, 0],
            [i32::MAX, 0, 0, 0],
        ] {
            assert_eq!(repair(invalid.as_mut_ptr(), [2].as_ptr()), -1);
        }
        pop_destroy(pop);
    }
}

unsafe extern "C" fn launch(device: *mut c_void, g: Grid, b: Batch) -> i32 {
    if g.rows == 32
        && g.forms == 6
        && b.n == 6
        && b.count == 3
        && b.both == 1
        && !g.bands.is_null()
        && unsafe { (*g.boxes).width } == 18944
        && unsafe { *b.order.add(7) } == 14
        && unsafe { *b.pitch.add(1) } == -377
        && unsafe { *b.ids.add(2) } == 2
        && !b.poses.is_null()
    {
        unsafe { *device.cast::<i32>() }
    } else {
        -1
    }
}

unsafe extern "C" fn restore(device: *mut c_void, g: Grid, b: Batch, keep: *const i32) -> i32 {
    unsafe { launch(device, g, b) + *keep.add(1) }
}

#[test]
fn by_value_cuda_callbacks_propagate_status() {
    if size_of::<usize>() == 8 {
        assert_eq!(size_of::<Grid>(), 24);
        assert_eq!(size_of::<Batch>(), 48);
        assert_eq!(size_of::<Rect>(), 8);
    }
    let native = shapes();
    let mut code = 41i32;
    let handle = (&mut code as *mut i32).cast();
    let mut out = [0; 36];
    unsafe {
        let pop = pop_create(&native, 32);
        assert_eq!(pop_prepare(pop, 6, IDS.as_ptr(), ANGLES.as_ptr(), -1.), 36);
        assert_eq!(
            pop_batch(
                pop,
                6,
                3,
                1,
                IDS.as_ptr(),
                ORDER.as_ptr(),
                PITCH.as_ptr(),
                out.as_mut_ptr(),
                handle,
                Some(launch)
            ),
            41
        );
        let mut call = |keep, f| {
            repair_launch(
                pop,
                6,
                3,
                1,
                IDS.as_ptr(),
                ORDER.as_ptr(),
                PITCH.as_ptr(),
                out.as_mut_ptr(),
                keep,
                handle,
                f,
            )
        };
        assert_eq!(call([0, 1, 0].as_ptr(), Some(restore)), 42);
        assert_eq!(call(null(), Some(restore)), -1);
        assert_eq!(call([0, 1, 0].as_ptr(), None), -1);
        pop_destroy(pop);
    }
}
