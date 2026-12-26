//! Optional single-pass vertex transform for Sparrow separation (4C).
use super::{Point, Rect, SPolygon};
use crate::geometry::{Transformation, geo_traits::TransformableFrom};

impl SPolygon {
    /// Preserves input order. Reflection order reversal is handled by the caller.
    /// Exposed for differential checks against the original two-pass kernel.
    #[doc(hidden)]
    pub fn transform_vertices_avx(dst: &mut [Point], src: &[Point], t: &Transformation) -> Rect {
        assert_eq!(dst.len(), src.len());
        #[cfg(target_arch = "x86_64")]
        if src.len() >= 4 && std::is_x86_feature_detected!("avx") {
            // SAFETY: CPU and OS support AVX. The slices have equal length.
            return unsafe { fused(dst, src, t) };
        }
        for (p, q) in dst.iter_mut().zip(src) {
            p.transform_from(q, t);
        }
        Self::generate_bounding_box(dst)
    }
}

#[cfg(target_arch = "x86_64")]
#[target_feature(enable = "avx")]
unsafe fn fused(dst: &mut [Point], src: &[Point], t: &Transformation) -> Rect {
    use std::arch::x86_64::*;
    const { assert!(size_of::<Point>() == 2 * size_of::<f32>()) };
    let m = t.matrix();
    let [a, b, c] = m[0].map(|v| v.into_inner());
    let [d, e, f] = m[1].map(|v| v.into_inner());
    let ax = _mm256_setr_ps(a, d, a, d, a, d, a, d);
    let by = _mm256_setr_ps(b, e, b, e, b, e, b, e);
    let tr = _mm256_setr_ps(c, f, c, f, c, f, c, f);
    let mut lo = _mm256_set1_ps(f32::MAX);
    let mut hi = _mm256_set1_ps(f32::MIN);
    let n = src.len() / 4 * 4;
    for i in (0..n).step_by(4) {
        // SAFETY: four consecutive repr(C) points fit in each slice at i.
        // Unaligned operations, distinct read and write slices, no padding.
        let p = unsafe { _mm256_loadu_ps(src.as_ptr().add(i).cast()) };
        let x = _mm256_mul_ps(ax, _mm256_moveldup_ps(p));
        let y = _mm256_mul_ps(by, _mm256_movehdup_ps(p));
        // Preserve (a*x + b*y) + c, including sin(pi) and signed zero.
        let q = _mm256_add_ps(_mm256_add_ps(x, y), tr);
        unsafe { _mm256_storeu_ps(dst.as_mut_ptr().add(i).cast(), q) };
        lo = _mm256_min_ps(q, lo);
        hi = _mm256_max_ps(q, hi);
    }
    let l = _mm_min_ps(_mm256_castps256_ps128(lo), _mm256_extractf128_ps::<1>(lo));
    let h = _mm_max_ps(_mm256_castps256_ps128(hi), _mm256_extractf128_ps::<1>(hi));
    let l = _mm_min_ps(l, _mm_movehl_ps(l, l));
    let h = _mm_max_ps(h, _mm_movehl_ps(h, h));
    let mut x0 = _mm_cvtss_f32(l);
    let mut y0 = _mm_cvtss_f32(_mm_shuffle_ps::<0x55>(l, l));
    let mut x1 = _mm_cvtss_f32(h);
    let mut y1 = _mm_cvtss_f32(_mm_shuffle_ps::<0x55>(h, h));
    for (p, q) in dst[n..].iter_mut().zip(&src[n..]) {
        p.transform_from(q, t);
        x0 = x0.min(p.0);
        y0 = y0.min(p.1);
        x1 = x1.max(p.0);
        y1 = y1.max(p.1);
    }
    // SIMD reduction can pick a different signed zero on a tie.
    if x0 == 0.0 || y0 == 0.0 || x1 == 0.0 || y1 == 0.0 {
        return SPolygon::generate_bounding_box(dst);
    }
    Rect::try_new(x0, y0, x1, y1).unwrap()
}
