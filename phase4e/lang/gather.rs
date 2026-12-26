#[cfg(simd)]
use std::arch::x86_64::*;

#[derive(Copy, Clone)]
#[repr(C)]
pub struct BoxPos {
    x: f64,
    y: f64,
    hx: f64,
    hy: f64,
    id: i32,
}
const _: () = assert!(std::mem::size_of::<BoxPos>() == 40);

#[inline(always)]
fn hit(b: BoxPos, c: BoxPos) -> bool {
    !((b.x - c.x).abs() >= b.hx + c.hx || (b.y - c.y).abs() >= b.hy + c.hy)
}

/// Caller provides n boxes, scratch space for 2*n doubles and capacity for
/// n*(n-1)/2 output pairs. All three buffers are valid and disjoint.
#[no_mangle]
pub unsafe extern "C" fn gather(
    a: *const BoxPos, n: usize, _scratch: *mut f64, out: *mut u64,
) -> usize {
    let mut count = 0usize;
    #[cfg(simd)]
    let (centres, radii) = (_scratch, _scratch.add(n));
    for i in 0..n {
        let b = *a.add(i);
        let mut j = 0usize;
        #[cfg(simd)]
        {
            *centres.add(i) = b.x;
            *radii.add(i) = b.hx;
            let (px, hx) = (_mm256_set1_pd(b.x), _mm256_set1_pd(b.hx));
            while j + 3 < i {
                let dx = _mm256_sub_pd(px, _mm256_loadu_pd(centres.add(j)));
                let ax = _mm256_andnot_pd(_mm256_set1_pd(-0.0), dx);
                let r = _mm256_add_pd(hx, _mm256_loadu_pd(radii.add(j)));
                let mut mask = 15 ^ _mm256_movemask_pd(_mm256_cmp_pd::<_CMP_GE_OQ>(ax, r));
                while mask != 0 {
                    let k = j + mask.trailing_zeros() as usize;
                    if hit(b, *a.add(k)) {
                        *out.add(count) = ((i as u64) << 32) | (k as u64);
                        count += 1;
                    }
                    mask &= mask - 1;
                }
                j += 4;
            }
        }
        while j < i {
            if hit(b, *a.add(j)) {
                *out.add(count) = ((i as u64) << 32) | (j as u64);
                count += 1;
            }
            j += 1;
        }
    }
    count
}
