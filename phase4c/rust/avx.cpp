// Standalone comparison library only. The solver never links this file.
// Compile with -O3 -mavx -ffp-contract=off and without -ffast-math.
#include <algorithm>
#include <cfloat>
#include <cstddef>
#include <cstring>
#include <immintrin.h>

// Two coordinates per point in contiguous repr(C) storage. Copy bytes instead
// of traversing an array of structs as a float array. Rust repeats its stock
// bbox reduction if any extremum is zero, exactly as in the Rust AVX path.
extern "C" void iu_avx(const unsigned char* src, unsigned char* dst, std::size_t n,
                       const float* m, float* box) {
    const __m256 ax = _mm256_setr_ps(m[0], m[3], m[0], m[3], m[0], m[3], m[0], m[3]);
    const __m256 by = _mm256_setr_ps(m[1], m[4], m[1], m[4], m[1], m[4], m[1], m[4]);
    const __m256 tr = _mm256_setr_ps(m[2], m[5], m[2], m[5], m[2], m[5], m[2], m[5]);
    __m256 lo = _mm256_set1_ps(FLT_MAX);
    __m256 hi = _mm256_set1_ps(-FLT_MAX);
    std::size_t i = 0;
    for (; i + 4 <= n; i += 4) {
        __m256 p;
        std::memcpy(&p, src + i * 2 * sizeof(float), sizeof(p));
        const __m256 x = _mm256_mul_ps(ax, _mm256_moveldup_ps(p));
        const __m256 y = _mm256_mul_ps(by, _mm256_movehdup_ps(p));
        const __m256 q = _mm256_add_ps(_mm256_add_ps(x, y), tr);
        std::memcpy(dst + i * 2 * sizeof(float), &q, sizeof(q));
        lo = _mm256_min_ps(q, lo);
        hi = _mm256_max_ps(q, hi);
    }
    __m128 l = _mm_min_ps(_mm256_castps256_ps128(lo), _mm256_extractf128_ps(lo, 1));
    __m128 h = _mm_max_ps(_mm256_castps256_ps128(hi), _mm256_extractf128_ps(hi, 1));
    l = _mm_min_ps(l, _mm_movehl_ps(l, l));
    h = _mm_max_ps(h, _mm_movehl_ps(h, h));
    float x0 = _mm_cvtss_f32(l), y0 = _mm_cvtss_f32(_mm_shuffle_ps(l, l, 0x55));
    float x1 = _mm_cvtss_f32(h), y1 = _mm_cvtss_f32(_mm_shuffle_ps(h, h, 0x55));
    for (; i < n; ++i) {
        float p[2];
        std::memcpy(p, src + i * sizeof(p), sizeof(p));
        const float q[] = {(m[0] * p[0] + m[1] * p[1]) + m[2],
                           (m[3] * p[0] + m[4] * p[1]) + m[5]};
        std::memcpy(dst + i * sizeof(q), q, sizeof(q));
        x0 = std::min(x0, q[0]);
        y0 = std::min(y0, q[1]);
        x1 = std::max(x1, q[0]);
        y1 = std::max(y1, q[1]);
    }
    box[0] = x0;
    box[1] = y0;
    box[2] = x1;
    box[3] = y1;
}

extern "C" void iu_empty(const unsigned char*, unsigned char*, std::size_t,
                         const float*, float*) {}
