use jagua_rs::geometry::fail_fast::SPSurrogate;
use jagua_rs::geometry::geo_traits::DistanceTo;
use jagua_rs::geometry::primitives::Circle;
use std::f32::consts::PI;

/// Calculates a proxy for the overlap area between two simple polygons (using poles).
/// Algorithm 3 from https://doi.org/10.48550/arXiv.2509.13329
#[inline(always)]
pub fn overlap_area_proxy(sp1: &SPSurrogate, sp2: &SPSurrogate, epsilon: f32) -> f32 {
    #[cfg(all(feature = "speed2", target_arch = "x86_64", not(feature = "simd")))]
    if use_wide(&sp2.poles) {
        // SAFETY: use_wide verified AVX2 support and the packed buffer capacity.
        let sum = unsafe { wide::sum::<false>(&sp1.poles, &sp2.poles, epsilon, 1., 1., f32::INFINITY, f32::INFINITY) };
        return sum.unwrap() * PI;
    }
    let mut total_overlap = 0.0;
    for p1 in &sp1.poles {
        for p2 in &sp2.poles {
            total_overlap += pole_term(p1, p2, epsilon);
        }
    }
    total_overlap *= PI;
    debug_assert!(total_overlap.is_normal());
    
    total_overlap
}

#[inline(always)]
fn pole_term(p1: &Circle, p2: &Circle, epsilon: f32) -> f32 {
    let pd = (p1.radius + p2.radius) - p1.center.distance_to(&p2.center);
    let decay = if pd >= epsilon { pd } else { epsilon.powi(2) / (-pd + 2.0 * epsilon) };
    decay * p1.radius.min(p2.radius)
}

#[cfg(all(feature = "loss-cut", not(feature = "simd")))]
#[inline(always)]
pub(crate) fn bounded_pair_loss(
    fixed: &jagua_rs::geometry::primitives::SPolygon,
    moving: &jagua_rs::geometry::primitives::SPolygon,
    weight: f32,
    remaining: f32,
) -> Option<f32> {
    use crate::consts::OVERLAP_PROXY_EPSILON_DIAM_RATIO;
    let epsilon = fixed.diameter().max(moving.diameter()) * OVERLAP_PROXY_EPSILON_DIAM_RATIO;
    let penalty = super::calc_shape_penalty(fixed, moving);
    let weighted = |sum: f32| ((sum * PI + epsilon.powi(2)).sqrt() * penalty) * weight;
    // The epsilon term alone can exhaust a tight bound, even if no pair of
    // poles intersects. A disjoint circle pair still has positive decay.
    if weighted(0.0) > remaining {
        return None;
    }
    let fixed_poles = &fixed.surrogate().poles;
    let moving_poles = &moving.surrogate().poles;
    if let (Some(p), Some(q)) = (fixed_poles.first(), moving_poles.first()) {
        if weighted(pole_term(p, q, epsilon)) > remaining {
            return None;
        }
    }

    // This estimate only decides whether to pay for an exact prefix check.
    // A high estimate delays pruning. A low estimate triggers verification.
    let unscaled = remaining / weight / penalty;
    let check_at = (unscaled * unscaled - epsilon.powi(2)) / PI;
    #[cfg(all(feature = "speed2", target_arch = "x86_64"))]
    if use_wide(moving_poles) {
        // SAFETY: the dispatch guard checks both the CPU and the buffer length.
        let sum = unsafe { wide::sum::<true>(fixed_poles, moving_poles, epsilon, penalty, weight, remaining, check_at) }?;
        let loss = weighted(sum);
        return (loss <= remaining).then_some(loss);
    }
    let (chunks, tail) = moving_poles.as_chunks::<4>();
    let mut sum = 0.0;
    for p1 in fixed_poles {
        for chunk in chunks {
            // Only the independent terms are batched. A horizontal vector
            // reduction would round at different places in the stock sum.
            for term in four_terms(p1, chunk, epsilon) {
                sum += term;
            }
        }
        for p2 in tail {
            sum += pole_term(p1, p2, epsilon);
        }
        // Applying the original rounding operations to an ordered prefix gives
        // a lower bound. Equality is observable in coordinate descent.
        if sum >= check_at && weighted(sum) > remaining {
            return None;
        }
    }
    let loss = weighted(sum);
    (loss <= remaining).then_some(loss)
}

#[cfg(all(feature = "loss-cut", not(feature = "simd"), target_arch = "x86_64"))]
#[inline(always)]
fn four_terms(p: &Circle, q: &[Circle; 4], eps: f32) -> [f32; 4] {
    use std::arch::x86_64::*;
    // SSE2 is part of the x86-64 baseline. All inputs are ordinary values;
    // storeu writes exactly four floats to the local array.
    unsafe {
        let x = _mm_setr_ps(q[0].center.0, q[1].center.0, q[2].center.0, q[3].center.0);
        let y = _mm_setr_ps(q[0].center.1, q[1].center.1, q[2].center.1, q[3].center.1);
        let r = _mm_setr_ps(q[0].radius, q[1].radius, q[2].radius, q[3].radius);
        let dx = _mm_sub_ps(_mm_set1_ps(p.center.0), x);
        let dy = _mm_sub_ps(_mm_set1_ps(p.center.1), y);
        let dist = _mm_sqrt_ps(_mm_add_ps(_mm_mul_ps(dx, dx), _mm_mul_ps(dy, dy)));
        let radius = _mm_set1_ps(p.radius);
        let pd = _mm_sub_ps(_mm_add_ps(radius, r), dist);
        let mask = _mm_cmpge_ps(pd, _mm_set1_ps(eps));
        let denom = _mm_sub_ps(_mm_set1_ps(2.0 * eps), pd);
        let decay = _mm_div_ps(_mm_set1_ps(eps * eps), denom);
        let selected = _mm_or_ps(_mm_and_ps(mask, pd), _mm_andnot_ps(mask, decay));
        let mut terms = [0.0; 4];
        _mm_storeu_ps(terms.as_mut_ptr(), _mm_mul_ps(selected, _mm_min_ps(radius, r)));
        terms
    }
}

#[cfg(all(feature = "loss-cut", not(feature = "simd"), not(target_arch = "x86_64")))]
#[inline(always)]
fn four_terms(p: &Circle, q: &[Circle; 4], eps: f32) -> [f32; 4] {
    q.map(|q| pole_term(p, &q, eps))
}

#[cfg(all(test, feature = "loss-cut", not(feature = "simd")))]
mod tests {
    use super::bounded_pair_loss;
    use crate::config::DEFAULT_SPARROW_CONFIG;
    use crate::quantify::quantify_collision_poly_poly;
    use jagua_rs::geometry::primitives::{Point, SPolygon};

    #[test]
    fn exact_at_neighboring_budgets() {
        let polygon = |offset: f32| {
            let mut shape = SPolygon::new(vec![
                Point(offset, 0.0), Point(offset + 32.0, 0.0),
                Point(offset + 32.0, 8.0), Point(offset, 16.0),
            ]).unwrap();
            shape.generate_surrogate(DEFAULT_SPARROW_CONFIG.cde_config.item_surrogate_config).unwrap();
            shape
        };
        let fixed = polygon(0.0);
        for moving in [polygon(0.0), polygon(15.25), polygon(320.0)] {
            for weight in [1.0, 3.7, 128.0] {
                let exact = quantify_collision_poly_poly(&fixed, &moving) * weight;
                for bound in [0.0, exact.next_down(), exact, exact.next_up(), f32::INFINITY] {
                    assert_eq!(bounded_pair_loss(&fixed, &moving, weight, bound).map(f32::to_bits),
                               (exact <= bound).then(|| exact.to_bits()));
                }
            }
        }
    }
}

#[cfg(all(feature = "speed2", target_arch = "x86_64", not(feature = "simd")))]
#[inline]
fn use_wide(poles: &[Circle]) -> bool {
    (8..=64).contains(&poles.len()) && std::is_x86_feature_detected!("avx2")
}

#[cfg(all(feature = "speed2", target_arch = "x86_64", not(feature = "simd")))]
mod wide {
    use super::*;
    use std::arch::x86_64::*;

    // Independent lanes form individual terms; all additions to the common sum
    // remain scalar, including the last partially occupied vector of each row.
    #[target_feature(enable = "avx2")]
    pub(super) unsafe fn sum<const BOUNDED: bool>(
        fixed: &[Circle], moving: &[Circle], eps: f32, penalty: f32, weight: f32,
        remaining: f32, check_at: f32,
    ) -> Option<f32> {
        let mut xs = [0.; 64];
        let mut ys = [0.; 64];
        let mut rs = [0.; 64];
        for (i, q) in moving.iter().enumerate() {
            xs[i] = q.center.0;
            ys[i] = q.center.1;
            rs[i] = q.radius;
        }
        let mut total = 0.;
        let groups = moving.len().div_ceil(8);
        for p in fixed {
            let radius = _mm256_set1_ps(p.radius);
            for group in 0..groups {
                let i = group * 8;
                // Every read fits the stack arrays, including the padded tail.
                let (x, y, r) = unsafe {
                    (_mm256_loadu_ps(xs.as_ptr().add(i)), _mm256_loadu_ps(ys.as_ptr().add(i)),
                     _mm256_loadu_ps(rs.as_ptr().add(i)))
                };
                let dx = _mm256_sub_ps(_mm256_set1_ps(p.center.0), x);
                let dy = _mm256_sub_ps(_mm256_set1_ps(p.center.1), y);
                let dist = _mm256_sqrt_ps(_mm256_add_ps(_mm256_mul_ps(dx, dx), _mm256_mul_ps(dy, dy)));
                let pd = _mm256_sub_ps(_mm256_add_ps(radius, r), dist);
                let mask = _mm256_cmp_ps::<_CMP_GE_OQ>(pd, _mm256_set1_ps(eps));
                let denom = _mm256_sub_ps(_mm256_set1_ps(2. * eps), pd);
                let decay = _mm256_div_ps(_mm256_set1_ps(eps * eps), denom);
                let selected = _mm256_blendv_ps(decay, pd, mask);
                let terms = _mm256_mul_ps(selected, _mm256_min_ps(radius, r));
                let terms: [f32; 8] = unsafe { std::mem::transmute(terms) };
                if i + 8 <= moving.len() {
                    for term in terms { total += term; }
                } else {
                    for term in &terms[..moving.len() - i] { total += term; }
                }
            }
            if BOUNDED && total >= check_at
                && ((total * PI + eps * eps).sqrt() * penalty) * weight > remaining {
                return None;
            }
        }
        Some(total)
    }
}

#[cfg(all(test, feature = "speed2", target_arch = "x86_64", not(feature = "simd")))]
#[test]
fn all_wide_tails_fold_like_scalar() {
    use jagua_rs::geometry::primitives::Point;
    if !std::is_x86_feature_detected!("avx2") { return; }
    let poles: Vec<_> = (0..64).map(|i| Circle {
        center: Point((i as f32 * 1.23) - 19., ((i * 17) % 23) as f32),
        radius: (1 + i % 9) as f32,
    }).collect();
    for n in 8..=64 {
        let eps = 0.1875;
        let mut value = 0.;
        for a in &poles[..11] {
            for b in &poles[..n] { value += pole_term(a, b, eps); }
        }
        // The dispatch and buffer range are checked above.
        let wide = unsafe { wide::sum::<false>(&poles[..11], &poles[..n], eps, 1., 1., f32::INFINITY, f32::INFINITY) }.unwrap();
        assert_eq!(value.to_bits(), wide.to_bits(), "length {n}");
    }
}
