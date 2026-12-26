/* Identical source in C11 and C++17. Mirror iu::Placed on 64-bit Linux. */
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#ifdef SIMD
#include <immintrin.h>
#endif

typedef struct { double x,y,hx,hy; int32_t id; } Box;
#ifdef __cplusplus
static_assert(sizeof(Box)==40);
extern "C"
#else
_Static_assert(sizeof(Box)==40, "Expected 64-bit box layout");
#endif
size_t gather(const Box *a, size_t n, double *scratch, uint64_t *out) {
    size_t count=0;
#ifdef SIMD
    double *centres=scratch,*radii=scratch+n;
#else
    (void)scratch;
#endif
    for (size_t i=0; i<n; ++i) {
        const Box b=a[i];
        size_t j=0;
#ifdef SIMD
        centres[i]=b.x;
        radii[i]=b.hx;
        const __m256d px=_mm256_set1_pd(b.x), hx=_mm256_set1_pd(b.hx);
        for (; j+3<i; j+=4) {
            const __m256d dx=_mm256_sub_pd(px,_mm256_loadu_pd(centres+j));
            const __m256d ax=_mm256_andnot_pd(_mm256_set1_pd(-0.),dx);
            const __m256d r=_mm256_add_pd(hx,_mm256_loadu_pd(radii+j));
            unsigned mask=15u^_mm256_movemask_pd(_mm256_cmp_pd(ax,r,_CMP_GE_OQ));
            for (;mask;mask&=mask-1) {
                const size_t k=j+__builtin_ctz(mask);
                if (fabs(b.x-a[k].x)>=b.hx+a[k].hx || fabs(b.y-a[k].y)>=b.hy+a[k].hy) continue;
                out[count++]=((uint64_t)i<<32)|k;
            }
        }
#endif
        for (; j<i; ++j) {
            if (fabs(b.x-a[j].x)>=b.hx+a[j].hx || fabs(b.y-a[j].y)>=b.hy+a[j].hy) continue;
            out[count++]=((uint64_t)i<<32)|j;
        }
    }
    return count;
}
