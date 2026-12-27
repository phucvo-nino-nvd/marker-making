// One block places every remaining part of one candidate marker in order.
// The base panel stack and local profiles are shared across all variants.
#include "slots.h"
#include <cuda_runtime.h>
namespace {
constexpr int threads = 256;
constexpr unsigned reject = 65535;
using Key = unsigned long long;
constexpr Key invalid = ~Key(0);
__device__ Key reduce(Key x) {
#pragma unroll
    for (int s = 16; s; s >>= 1)
        x = min(x, __shfl_down_sync(0xffffffffu, x, s));
    return x;
}
// Measure how much narrow space a candidate leaves and whether a
// horizontal gap is enclosed or still open to the end of the strip.
// Scores affect ranking only, after every mask slab has been checked.
__device__ int waste(int x) {
    int d = (max(x, 0) + 2) / 4;
    return (4 * d * 9216) / (9216 + d * d);
}
__device__ int variation(int profile, int width, const Interval *gaps, const int *counts, int stride,
                         const Section *spans, int height, int x, int y, bool open) {
    int fragments = 0, voids = 0;
    for (int i = 0; i < 8; i++) {
        int idx = ((2 * i + 1) * height) / 16;
        Section s = spans[idx];
        // Score only the larger occupied part, with the usual bounds.
        // Both parts have already passed the exact interval test.
        if (open && s.pocket) {
            Section gap = spans[idx + s.pocket];
            if (gap.l - s.l >= s.r - gap.r)
                s.r = gap.l;
            else
                s.l = gap.r;
        }
        int r = y + s.dy, lo = 0, hi = counts[r];
        int end = x + s.r;
        while (lo < hi) {
            int m = (lo + hi) / 2;
            if (gaps[m * stride + r].r < end)
                lo = m + 1;
            else
                hi = m;
        }
        if (lo >= counts[r])
            continue;
        Interval q = gaps[lo * stride + r];
        int a = x + s.l - q.l, b = q.r - end;
        fragments += waste(a) + waste(b) - waste(q.r - q.l);
        // If the free interval reaches the right boundary, only the
        // new gap to the left becomes enclosed. Otherwise placing
        // this slab removes its width from already enclosed space.
        int change = q.r == width ? a : int(s.l) - int(s.r);
        voids += max(-1100, min(1100, change));
    }
    if (profile == 1)
        return max(40 * fragments, 0);
    if (profile == 2)
        return 14 * voids;
    return 9 * voids + 26 * fragments;
}
#ifdef IU_CUDA_CACHE
// PR #1 "cache". launch.cpp limits batches to 2048 rows and checks that
// each section in a form writes a different row. Only probes use the cache.
struct RowIndex {
    int counts[2048];
    unsigned tail[2048];
    int previous[2048];

    __device__ void refresh(const Interval *gaps, const int *lengths, int stride, int row) {
        int n = lengths[row];
        counts[row] = n;
        Interval last = n ? gaps[(n - 1) * stride + row] : Interval{0, 0};
        tail[row] = unsigned(last.l) | (unsigned(last.r) << 16);
        previous[row] = n > 1 ? int(gaps[(n - 2) * stride + row].r) : -1;
    }
};
#else
struct RowIndex {
    const int *counts;
};
#endif
// At a fixed ordinate each slab must lie inside a single free interval.
// A violated constraint jumps to the left boundary of the next usable
// gap. Earlier probes then have to be satisfied again at the new x.
__device__ int start_at(const Interval *__restrict__ base, int stride, const RowIndex &rows, int u,
                        Section s, int x) {
    int count = rows.counts[u];
    if (!count)
        return reject;
    const int end = x + s.r;
    const int length = int(s.r) - s.l;
#ifdef IU_CUDA_CACHE
    unsigned packed = rows.tail[u];
    Interval a = {uint16_t(packed), uint16_t(packed >> 16)};
#else
    Interval a = base[stride * (count - 1)];
#endif
    if (end > a.r)
        return reject;
    if (x + s.l >= a.l)
        return x;
#ifdef IU_CUDA_CACHE
    if (count == 1 || rows.previous[u] < end)
#else
    if (count == 1 || base[stride * (count - 2)].r < end)
#endif
        return int(a.r) - a.l >= length ? int(a.l) - s.l : reject;
    int lo = 0, hi = count - 1;
    while (lo < hi) {
        int mid = (lo + hi) / 2;
        if (base[mid * stride].r < end)
            lo = mid + 1;
        else
            hi = mid;
    }
    for (int j = lo; j < count; j++) {
        Interval b = base[j * stride];
        if (int(b.r) - b.l >= length)
            return max(x, int(b.l) - s.l);
    }
    return reject;
}
__device__ bool split(Interval *base, int stride, int &count, Section s, int x, int capacity) {
    int l = x + s.l, r = x + s.r;
    int lo = 0, hi = count;
    while (lo < hi) {
        int mid = (lo + hi) / 2;
        if (base[mid * stride].r < r)
            lo = mid + 1;
        else
            hi = mid;
    }
    if (lo >= count)
        return false;
    Interval old = base[lo * stride];
    if (l < old.l || r > old.r)
        return false;
    Interval left = {old.l, uint16_t(l)}, right = {uint16_t(r), old.r};
    bool keep_left = l > old.l, keep_right = r < old.r;
    // Under capacity pressure it is always safe to forgo a pocket.
    if (keep_left && keep_right && count == capacity) {
        if (l - old.l >= old.r - r)
            keep_right = false;
        else
            keep_left = false;
    }
    if (keep_left && keep_right) {
        for (int j = count; j > lo + 1; j--)
            base[j * stride] = base[(j - 1) * stride];
        base[lo * stride] = left;
        base[(lo + 1) * stride] = right;
        count++;
    } else if (keep_left || keep_right) {
        base[lo * stride] = keep_left ? left : right;
    } else {
        for (int j = lo; j + 1 < count; j++)
            base[j * stride] = base[(j + 1) * stride];
        count--;
    }
    return true;
}
} // namespace
extern "C" __global__ void prepare_slots(SlotBatch p, Plan w) {
    int t = blockIdx.x * blockDim.x + threadIdx.x;
    int b = blockIdx.y;
    if (t < p.rows * p.capacity)
        w.gaps[b * p.rows * p.capacity + t] = w.init[(b < p.solid ? p.rows * p.capacity : 0) + t];
    if (t < p.rows)
        w.length[b * p.rows + t] = w.init_len[(b < p.solid ? p.rows : 0) + t];
}
extern "C" __global__ void fill_slots(SlotBatch p, Plan w, int first, int end) {
    int b = blockIdx.x, t = threadIdx.x;
    if (b >= p.layouts || blockDim.x != threads)
        return;
    Result *out = w.result + b * p.objects;
    const Pick *order = w.order + b * p.objects;
    if (first && !out[first - 1].form)
        return;
    Interval *gaps = w.gaps + b * p.rows * p.capacity;
    int *counts = w.length + b * p.rows;
    uint32_t *lower = w.lower + b * p.rotations * p.rows;
#ifdef IU_CUDA_CACHE
    // Each launch resumes a batch from global memory, including first > 0.
    __shared__ RowIndex rows;
    for (int row = t; row < p.rows; row += threads)
        rows.refresh(gaps, counts, p.rows, row);
    __syncthreads();
#else
    const RowIndex rows{counts};
#endif
    __shared__ Key choices[threads / 32];
    __shared__ int failed;
    __shared__ int saturated;
    // Each waste() is between 0 and 192. The fragment term ranges
    // over [-192,384] and void changes are clipped to [-1100,1100].
    // Keep even ties, including the secondary orientation order.
    const bool open = b >= p.solid;
    int rule = b & 3;
    int window = rule == 0 ? 0 : rule == 1 ? 40 * 8 * 384 :
                 rule == 2 ? 14 * 8 * 2200 : 9 * 8 * 2200 + 26 * 8 * 576;
    for (int k = first; k < end; k++) {
        Pick q = order[k];
        bool reuse = k > 0 && q.first == order[k - 1].first && q.count == order[k - 1].count;
        int begin_y = 0, end_y = 0;
        int begin_x = 0, end_x = 0;
        if (reuse) {
            const Result previous = out[k - 1];
            begin_x = previous.x;
            end_x = begin_x + w.forms[previous.form - 1].width;
            begin_y = previous.y;
            end_y = begin_y + w.forms[previous.form - 1].height;
        }
        Key best = invalid;
        // All lanes enter the reduction, including a partial final tile.
        // A warp's current minimum bounds any future competitive position.
        for (int offset = 0; offset < p.rows * q.count; offset += threads) {
            unsigned bound_in_warp = __reduce_min_sync(0xffffffffu, unsigned(best >> 32));
            int cutoff = int(min(bound_in_warp, 0x3fffffffu)) + window;
            int j = offset + t;
            if (j >= p.rows * q.count)
                continue;
            int a = j / p.rows, y = j % p.rows;
            Form f = w.forms[q.first + a];
            if (y + f.height > p.rows)
                continue;
            unsigned prior = reuse ? lower[j] : 0;
            int x = int(prior & 65535);
            // A certified minimum survives a new placement touching
            // disjoint slabs, including pruning at the interval limit.
            bool valid = bool(prior >> 16) &&
                         (y >= end_y || y + f.height <= begin_y ||
                           (k > first && !saturated && (x >= end_x || x + f.width <= begin_x)));
            int cost = f.width * 256 + q.slope * y;
            int bound = min(p.width - f.width,
                            int((min(cutoff, best == invalid ? 0x3fffffff : int(best >> 32)) - cost) / 256));
            int checked = valid ? f.height : 0;
            int iter = 0, probe = 0;
            while (x <= bound && checked < f.height && iter < 8192) {
                Section s = w.slices[f.start + probe];
                int u = y + s.dy;
                int next;
                if (open && s.pocket) {
                    Section gap = w.slices[f.start + probe + s.pocket];
                    Section left{s.l, gap.l, s.dy, 0};
                    Section right{gap.r, s.r, s.dy, 0};
                    next = max(start_at(gaps + u, p.rows, rows, u, left, x),
                               start_at(gaps + u, p.rows, rows, u, right, x));
                    // Taking the max can invalidate the half that did not
                    // force the jump. Recheck this slab at the new origin.
                    if (next != x) {
                        x = next;
                        checked = 0;
                        iter++;
                        continue;
                    }
                } else {
                    next = start_at(gaps + u, p.rows, rows, u, s, x);
                }
                if (next != x)
                    checked = 0;
                x = next;
                checked++;
                probe++;
                if (probe == f.height)
                    probe = 0;
                iter++;
            }
            lower[j] = unsigned(x) | (unsigned(checked == f.height) << 16);
            if (checked == f.height && x <= bound) {
                unsigned score = unsigned(cost + 256 * x);
                best = min(best, (Key(score) << 32) | (Key(j) << 16) | Key(x));
            }
        }
        if ((b & 3) != 0 && best != invalid) {
            int j = int((best >> 16) & 65535u);
            Form f = w.forms[q.first + j / p.rows];
            int charge = variation(b & 3, p.width, gaps, counts, p.rows, w.slices + f.start, f.height,
                                   int(best & 65535u), j % p.rows, open);
            // Bias all alternatives equally so signed rewards do not wrap.
            best += Key(262144 + charge) << 32;
        }
        best = reduce(best);
        if (!(t & 31))
            choices[t / 32] = best;
        if (!t)
            failed = 0;
        __syncthreads();
        if (!t)
            saturated = 0;
        if (t < 32) {
            best = t < threads / 32 ? choices[t] : invalid;
            best = reduce(best);
            if (!t)
                choices[0] = best;
        }
        __syncthreads();
        best = choices[0];
        if (best == invalid)
            return;
        int x = int(best & 65535), index = int((best >> 16) & 65535);
        int y = index % p.rows, a = q.first + index / p.rows;
        Form f = w.forms[a];
        for (int j = t; j < f.height; j += threads) {
            Section s = w.slices[f.start + j];
            if (!open)
                s.pocket = 0;
            int u = y + s.dy;
            // If an interval was dropped under capacity pressure,
            // horizontal separation alone does not certify reuse.
            if (counts[u] + (s.pocket != 0) >= p.capacity)
                atomicExch(&saturated, 1);
            // A near-full row can drop the whole opening if both
            // parts fit the same free interval. Otherwise their original
            // intervals were disjoint, so trimming one cannot lose the other.
            bool ok;
            if (!s.pocket) {
                ok = split(gaps + u, p.rows, counts[u], s, x, p.capacity);
            } else if (counts[u] + 2 > p.capacity
                       && split(gaps + u, p.rows, counts[u], s, x, p.capacity)) {
                ok = true;
            } else {
                Section gap = w.slices[f.start + j + s.pocket];
                Section left{s.l, gap.l, s.dy, 0};
                Section right{gap.r, s.r, s.dy, 0};
                ok = split(gaps + u, p.rows, counts[u], left, x, p.capacity)
                    && split(gaps + u, p.rows, counts[u], right, x, p.capacity);
            }
#ifdef IU_CUDA_CACHE
            // Publish both splits of a pocket before the existing block barrier.
            rows.refresh(gaps, counts, p.rows, u);
#endif
            if (!ok)
                atomicExch(&failed, 1);
        }
        __syncthreads();
        if (failed)
            return;
        if (!t)
            out[k] = {uint16_t(x), uint16_t(y), uint16_t(a + 1), q.kind};
        __syncthreads();
    }
}
