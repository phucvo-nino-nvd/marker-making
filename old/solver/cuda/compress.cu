// One original-outline distance map per type, shared by all its copies and angles.
// All scores here are proposals. Only the host's f64 checks can accept a layout.
#include "model.h"
#include <cuda_runtime.h>
#include <float.h>

__device__ float sq(float a) { return a * a; }
__device__ float sat(float a) { return fmaxf(0.f, fminf(1.f, a)); }
__device__ float sign_noise(unsigned x) {
    x ^= x >> 16;
    x *= 0x7feb352du;
    x ^= x >> 15;
    x *= 0x846ca68bu;
    x ^= x >> 16;
    return float(x >> 8) * (2.f / 16777216.f) - 1.f;
}

extern "C" __global__ void field(Params p, Workspace w) {
    const Outline s = w.shape[blockIdx.y];
    int idx = int(blockIdx.x) * blockDim.x + threadIdx.x;
    if (idx >= s.nx * s.ny || !s.count) return;
    float x = s.x0 + (idx % s.nx) * p.cell;
    float y = s.y0 + (idx / s.nx) * p.cell;
    float dist2 = FLT_MAX;
    bool inside = false;
    Vec2 a = w.vertex[s.first + s.count - 1];
    for (int j = 0; j < s.count; j++) {
        Vec2 b = w.vertex[s.first + j];
        float ux = b.x - a.x, uy = b.y - a.y;
        float vx = x - a.x, vy = y - a.y;
        float u = sat((ux * vx + uy * vy) / fmaxf(1.e-15f, ux * ux + uy * uy));
        dist2 = fminf(dist2, sq(vx - u * ux) + sq(vy - u * uy));
        if ((a.y > y) != (b.y > y) && vx < ux * vy / uy) inside = !inside;
        a = b;
    }
    w.sdf[s.offset + idx] = (inside ? -1.f : 1.f) * sqrtf(dist2);
}

extern "C" __global__ void initialize(Params p, Workspace w) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= p.pieces) return;
    int lane = blockIdx.y;
    int k = lane * p.pieces + i;
    if (i == 0) w.score[lane] = {FLT_MAX, FLT_MAX};
    Pose a = w.input[i];
    float relative = sat(a.x / (p.width + p.excess));
    unsigned key = p.seed + 16127u * lane + 2654435761u * i;
    float jitter = (lane & 7) >= 4 ? fminf(2.0f, 0.25f + 0.14f * p.excess) : 0.f;
    float amount = (lane % 4 == 0 || lane % 4 == 3) ? 1.f : 0.65f;
    float x = a.x - amount * p.excess * relative + jitter * sign_noise(key);
    float y = a.y + jitter * sign_noise(key + 1);
    float angle = a.angle + jitter * w.shape[a.kind].inv_radius * sign_noise(key + 2);
    float si, co;
    sincosf(angle, &si, &co);
    w.state[k] = {x, y, angle, co, si, 0.f, 0.f, 0.f};
    w.push[k] = {};
}

// Return the distance and its local gradient. Boxes are padded by more
// than the activation distance, so sites outside the field can be skipped.
__device__ float sample(const Outline &s, const float *field, float x, float y, float cell, float &gx,
                        float &gy) {
    if (s.radius > 0) {
        float r = sqrtf(x * x + y * y);
        gx = r > 1.e-7f ? x / r : 1.f;
        gy = r > 1.e-7f ? y / r : 0.f;
        return r - s.radius;
    }
    x = (x - s.x0) / cell;
    y = (y - s.y0) / cell;
    if (!(x >= 0 && y >= 0 && x < s.nx - 1 && y < s.ny - 1)) return FLT_MAX;
    const int i = int(x), j = int(y);
    const float *f = field + s.offset + j * s.nx + i;
    x -= i;
    y -= j;
    float a = f[0], b = f[1], c = f[s.nx], d = f[s.nx + 1];
    gx = (b - a) + y * ((d - c) - (b - a));
    gy = (c - a) + x * ((d - b) - (c - a));
    float scale = rsqrtf(fmaxf(1.e-12f, gx * gx + gy * gy));
    gx *= scale;
    gy *= scale;
    float l = a + x * (b - a);
    return l + y * (c + x * (d - c) - l);
}

__device__ void add(Push *f, float x, float y, float r, float weight, float error) {
    atomicAdd(&f->x, x);
    atomicAdd(&f->y, y);
    atomicAdd(&f->angle, r);
    atomicAdd(&f->weight, weight);
    atomicAdd(&f->energy, error * error);
    atomicMax(reinterpret_cast<unsigned *>(&f->peak), __float_as_uint(error));
}

// One warp per directed pair. Endpoints, edge samples and the reverse
// direction are all needed for concave parts. Self pairs test the walls.
extern "C" __global__ void collisions(Params p, Workspace w, int step) {
    const int id = (int(blockIdx.x) * blockDim.x + threadIdx.x) / 32;
    if (id >= p.pairs) return;
    const Pair ij = w.pair[id];
    const int lane = blockIdx.y;
    const int i = lane * p.pieces + ij.i, j = lane * p.pieces + ij.j;
    const int tid = threadIdx.x & 31;
    const State a = w.state[i], b = w.state[j];
    const Outline u = w.shape[w.input[ij.i].kind], v = w.shape[w.input[ij.j].kind];
    const float pad = 0.0125f + 0.015f * (lane % 3);
    const float width = p.width + ((lane % 4 == 1 || lane % 4 == 2)
                                       ? 0.35f * p.excess * sat(1.f - 3.f * float(step) / p.steps)
                                       : 0.f);
    const bool guided = lane >= 8;
    float worst = guided ? -0.6f : 0.f, nx = 0, ny = 0, ra = 0, rb = 0;
    for (int m = tid; m < u.samples; m += 32) {
        Vec2 pt = w.vertex[u.points + m];
        float ax = a.cos_a * pt.x - a.sin_a * pt.y, ay = a.sin_a * pt.x + a.cos_a * pt.y;
        float x = a.x + ax, y = a.y + ay, dx = x - b.x, dy = y - b.y;
        float error, gx = 0, gy = 0;
        if (i == j) {
            error = pad - x;
            gx = 1;
            if (x + pad - width > error) {
                error = x + pad - width;
                gx = -1;
            }
            if (pad - y > error) {
                error = pad - y;
                gx = 0;
                gy = 1;
            }
            if (y + pad - p.height > error) {
                error = y + pad - p.height;
                gx = 0;
                gy = -1;
            }
        } else {
            float sx = 0, sy = 0;
            float sdf = sample(v, w.sdf, b.cos_a * dx + b.sin_a * dy, b.cos_a * dy - b.sin_a * dx,
                               p.cell, sx, sy);
            error = 1.f + pad - sdf;
            gx = b.cos_a * sx - b.sin_a * sy;
            gy = b.sin_a * sx + b.cos_a * sy;
        }
        if (error > worst) {
            worst = error;
            nx = gx;
            ny = gy;
            ra = (ax * gy - ay * gx) * u.inv_radius;
            rb = i == j ? 0.f : (dy * gx - dx * gy) * v.inv_radius;
        }
    }
    for (int shift = 16; shift; shift >>= 1) {
        float e = __shfl_down_sync(0xffffffff, worst, shift);
        float x = __shfl_down_sync(0xffffffff, nx, shift);
        float y = __shfl_down_sync(0xffffffff, ny, shift);
        float r = __shfl_down_sync(0xffffffff, ra, shift);
        float s = __shfl_down_sync(0xffffffff, rb, shift);
        if (e > worst) {
            worst = e;
            nx = x;
            ny = y;
            ra = r;
            rb = s;
        }
    }
    if (!tid) {
        float correction = worst;
        if (guided) {
            int k = lane * p.pairs + id;
            // A slowly decaying nonnegative multiplier keeps pushing
            // pairs that remain compressed after the immediate correction.
            float rate = (lane % 4 < 2 ? 0.04f : 0.095f);
            float relax = lane % 2 ? 0.9925f : 0.976f;
            float pressure = fmaxf(0.f, relax * w.pressure[k] + rate * worst);
            pressure = fminf(pressure, 4.f);
            w.pressure[k] = pressure;
            correction += pressure;
            if (worst <= -0.6f) return;
        }
        if (correction <= 0) return;
        worst = fmaxf(0.f, worst);
        float rot = lane % 4 == 3 ? 0.22f : (lane % 4 == 1 ? 1.7f : 0.8f);
        float denom = (i == j ? 1.f : 2.f) + rot * (ra * ra + rb * rb);
        float load = (i == j ? 1.f : 0.55f);
        float move = load * correction / denom;
        add(w.push + i, move * nx, move * ny, move * rot * ra, load, worst);
        if (i != j) add(w.push + j, -move * nx, -move * ny, move * rot * rb, load, 0.f);
    }
}

// Conserve a snapshot of the best complete population member seen at
// the real target. Keep positions, angles and momenta in device memory.
extern "C" __global__ void update(Params p, Workspace w, int step) {
    const int lane = blockIdx.x, tid = threadIdx.x, base = lane * p.pieces;
    __shared__ float energy[256], peak[256];
    __shared__ int improved;
    float sum = 0.f, mx = 0.f;
    for (int k = tid; k < p.pieces; k += 256) {
        Push f = w.push[base + k];
        sum += f.energy;
        mx = fmaxf(mx, f.peak);
    }
    energy[tid] = sum;
    peak[tid] = mx;
    __syncthreads();
    for (int j = 128; j; j >>= 1) {
        if (tid < j) {
            energy[tid] += energy[tid + j];
            peak[tid] = fmaxf(peak[tid], peak[tid + j]);
        }
        __syncthreads();
    }
    if (!tid) {
        float value = energy[0] + 4.f * sq(peak[0]);
        improved =
            (lane % 4 == 0 || lane % 4 == 3 || step * 3 >= p.steps) && value < w.score[lane].energy;
        if (improved) w.score[lane] = {value, peak[0]};
    }
    __syncthreads();
    for (int k = tid; k < p.pieces; k += 256) {
        int idx = base + k;
        State s = w.state[idx];
        int kind = w.input[k].kind;
        if (improved) w.best[idx] = {s.x, s.y, s.angle, kind};
        Push f = w.push[idx];
        w.push[idx] = {};
        float beta = lane >= 8 ? 0.52f + 0.064f * ((lane / 2) % 4) : 0.58f + 0.095f * ((lane / 2) % 4);
        // Accelerate across contact chains, then damp the final steps.
        if (lane < 8) {
            beta = (0.95f + 0.009f * ((lane / 2) % 4)) *
                   (1.f - 0.24f * sat(6.f * float(step) / p.steps - 5.f));
        }
        float gain = (lane % 2 ? 0.66f : 0.92f) / fmaxf(1.f, f.weight);
        if (lane < 8) gain *= 0.74f;
        float dx = s.vx * beta + gain * f.x;
        float dy = s.vy * beta + gain * f.y;
        float da = s.omega * beta + gain * f.angle;
        float norm = rsqrtf(1.e-9f + dx * dx + dy * dy + da * da);
        float clip = fminf(1.f, norm * 3.5f);
        s.vx = dx * clip;
        s.vy = dy * clip;
        s.omega = da * clip;
        s.x += s.vx;
        s.y += s.vy;
        s.angle += s.omega * w.shape[kind].inv_radius;
        // A candidate may slide freely over the distance being compressed.
        // Elsewhere keep every vertex within p.travel of the swept input
        // box. For rotations, r * |delta angle| bounds the chord length.
        // The host expands both boxes by this amount plus the cutting gap.
        const Pose initial = w.input[k];
        const Outline shape = w.shape[kind];
        float r = shape.radius > 0.f ? 0.f : 1.44f / shape.inv_radius;
        float pivot = fminf(initial.x, fmaxf(initial.x - p.excess, s.x));
        float drift = fmaxf(fabsf(s.x - pivot), fabsf(s.y - initial.y));
        float change = drift + r * fabsf(s.angle - initial.angle);
        if (change > p.travel) {
            float fraction = p.travel / change;
            s.x = pivot + fraction * (s.x - pivot);
            s.y = initial.y + fraction * (s.y - initial.y);
            s.angle = initial.angle + fraction * (s.angle - initial.angle);
            s.vx = s.vy = s.omega = 0.f;
        }
        sincosf(s.angle, &s.sin_a, &s.cos_a);
        w.state[idx] = s;
    }
}
