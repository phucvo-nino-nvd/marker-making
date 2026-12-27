//! Four support tests at once. Preserve the scalar order of products, sums,
//! comparisons and emitted segments, including coincident supports.
use super::{Segment, Shape, V};
use std::arch::x86_64::*;

#[derive(Default)]
pub(super) struct Support {
    prev_x: [f64; 4],
    prev_y: [f64; 4],
    next_x: [f64; 4],
    next_y: [f64; 4],
}

pub(super) fn prepare(ring: &[V]) -> Vec<Support> {
    if ring.len() < 16 || !std::is_x86_feature_detected!("avx2") {
        return Vec::new();
    }
    let mut blocks = Vec::with_capacity(ring.len().div_ceil(4));
    for (i, &v) in ring.iter().enumerate() {
        let lane = i % 4;
        if lane == 0 {
            blocks.push(Support::default());
        }
        let group = &mut blocks[i / 4];
        let prev = ring[if i == 0 { ring.len() - 1 } else { i - 1 }] - v;
        let next = ring[(i + 1) % ring.len()] - v;
        group.prev_x[lane] = prev.x;
        group.prev_y[lane] = prev.y;
        group.next_x[lane] = next.x;
        group.next_y[lane] = next.y;
    }
    blocks
}

#[target_feature(enable = "avx2")]
pub(super) unsafe fn candidates(a: &Shape, b: &Shape, lines: &mut Vec<Segment>) {
    let eps = _mm256_set1_pd(1e-8);
    let mut p = *a.ring.last().unwrap();
    for &q in &a.ring {
        if q.y - p.y > 1e-11 {
            let x = _mm256_set1_pd(q.y - p.y);
            let y = _mm256_set1_pd(p.x - q.x);
            for (block, s) in b.supports.iter().enumerate() {
                // Each input contains exactly four doubles. No over-read at the tail.
                let support = |dx: &[f64; 4], dy: &[f64; 4]| {
                    let (vx, vy) =
                        unsafe { (_mm256_loadu_pd(dx.as_ptr()), _mm256_loadu_pd(dy.as_ptr())) };
                    let dot = _mm256_add_pd(_mm256_mul_pd(x, vx), _mm256_mul_pd(y, vy));
                    _mm256_cmp_pd::<_CMP_LE_OQ>(dot, eps)
                };
                let mut mask = _mm256_movemask_pd(_mm256_and_pd(
                    support(&s.prev_x, &s.prev_y),
                    support(&s.next_x, &s.next_y),
                )) as u32;
                while mask != 0 {
                    let i = 4 * block + mask.trailing_zeros() as usize;
                    let Some(v) = b.ring.get(i) else { break }; // padded lanes
                    lines.push(Segment::new(p.y + v.y, q.y + v.y, p.x + v.x, q.x + v.x));
                    mask &= mask - 1;
                }
            }
        }
        p = q;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn same_supports_in_same_order_for_concave_shapes() {
        if !std::is_x86_feature_detected!("avx2") {
            return;
        }
        for n in 16..=53 {
            let ring: Vec<_> = (0..n)
                .map(|i| {
                    let (s, c) = (std::f64::consts::TAU * i as f64 / n as f64).sin_cos();
                    let radius = if i % 3 == 0 { 1.0 } else { 3.5 };
                    V::new(c * radius, s * radius)
                })
                .collect();
            let a = Shape::new(&ring, false, false);
            let b = Shape::new(&ring, true, true);
            let (mut scalar, mut packed) = (Vec::new(), Vec::new());
            super::super::scalar_candidates(&a, &b, &mut scalar);
            unsafe {
                candidates(&a, &b, &mut packed);
            }
            assert_eq!(scalar.len(), packed.len());
            let bits = |s: &Segment| [s.lo, s.hi, s.x0, s.x1, s.slope].map(f64::to_bits);
            for (x, y) in scalar.iter().zip(&packed) {
                assert_eq!(bits(x), bits(y));
            }
        }
    }
}
