// Dynamically load the driver. A missing driver or a busy gate leaves the CPU
// search available. Never switch devices or retain a context between leases.
#include "model.h"
#include "slots.h"
#include <algorithm>
#include <chrono>
#include <cstring>
#include <cuda.h>
#include <dlfcn.h>

// CUDA 13 hides the v2 declaration. LOAD still resolves the same driver ABI.
#if CUDA_VERSION >= 13000
extern "C" CUresult CUDAAPI cuCtxCreate_v2(CUcontext *, unsigned int, CUdevice);
#endif

namespace {
using Clock = std::chrono::steady_clock;
struct Library {
    void *lib = dlopen("libcuda.so.1", RTLD_NOW | RTLD_LOCAL);
    ~Library() {
        if (lib)
            dlclose(lib);
    }
};
struct Context {
    CUcontext handle = nullptr;
    decltype(&cuCtxDestroy_v2) destroy;
    ~Context() {
        if (handle)
            destroy(handle);
    }
};
struct DeviceBuffer {
    CUdeviceptr ptr;
    decltype(&cuMemFree_v2) release;
    ~DeviceBuffer() {
        if (ptr)
            release(ptr);
    }
};
struct Timer {
    Clock::time_point start;
    Stats &stats;
    float elapsed() const {
        return std::chrono::duration<float, std::milli>(Clock::now() - start).count();
    }
    ~Timer() { stats.elapsed_ms = elapsed(); }
};
template <typename T> T *reserve(CUdeviceptr base, size_t &bytes, size_t count) {
    T *ptr = reinterpret_cast<T *>(base + bytes);
    bytes = (bytes + sizeof(T) * count + 255) & ~size_t(255);
    return ptr;
}
Workspace plan(Params p, CUdeviceptr base, size_t &bytes) {
    Workspace w;
    bytes = 0;
    w.shape = reserve<Outline>(base, bytes, p.kinds);
    w.vertex = reserve<Vec2>(base, bytes, p.points);
    w.input = reserve<Pose>(base, bytes, p.pieces);
    w.pair = reserve<Pair>(base, bytes, p.pairs);
    w.pressure = reserve<float>(base, bytes, size_t(p.pairs) * p.lanes);
    w.sdf = reserve<float>(base, bytes, p.cells);
    size_t n = size_t(p.lanes) * p.pieces;
    w.state = reserve<State>(base, bytes, n);
    w.push = reserve<Push>(base, bytes, n);
    w.best = reserve<Pose>(base, bytes, n);
    w.score = reserve<Score>(base, bytes, p.lanes);
    return w;
}
} // namespace

#define LOAD(name)                                                                                      \
    auto name = reinterpret_cast<decltype(&::name)>(dlsym(lib.lib, #name));                             \
    if (!name)                                                                                          \
    return -1
#define CHECK(call)                                                                                     \
    do {                                                                                                \
        CUresult rc = (call);                                                                           \
        if (rc != CUDA_SUCCESS) {                                                                       \
            stats->line = __LINE__;                                                                     \
            return int(rc);                                                                             \
        }                                                                                               \
    } while (0)

namespace {
int open_device(const Library &lib, Context &ctx, CUmodule &mod, const void *fatbin,
                const unsigned char *expected_uuid, size_t bytes, Timer &timer, float budget_ms,
                Stats *stats) {
    if (!lib.lib)
        return -1;
    LOAD(cuInit);
    LOAD(cuDeviceGetCount);
    LOAD(cuDeviceGet);
    LOAD(cuDeviceGetUuid_v2);
    LOAD(cuCtxCreate_v2);
    LOAD(cuCtxDestroy_v2);
    LOAD(cuMemGetInfo_v2);
    LOAD(cuModuleLoadData);
    CHECK(cuInit(0));
    int count = 0;
    CHECK(cuDeviceGetCount(&count));
    if (count != 1)
        return -2;
    CUdevice dev;
    CHECK(cuDeviceGet(&dev, 0));
    CUuuid uuid;
    CHECK(cuDeviceGetUuid_v2(&uuid, dev));
    if (std::memcmp(uuid.bytes, expected_uuid, 16) != 0)
        return -2;
    if (timer.elapsed() >= budget_ms)
        return -4;
    ctx.destroy = cuCtxDestroy_v2;
    CHECK(cuCtxCreate_v2(&ctx.handle, CU_CTX_SCHED_BLOCKING_SYNC, dev));
    size_t free_mem, total;
    CHECK(cuMemGetInfo_v2(&free_mem, &total));
    if (free_mem < bytes + (size_t(2) << 30))
        return -3;
    CHECK(cuModuleLoadData(&mod, fatbin));
    return 0;
}
} // namespace

extern "C" int iu_compress(const void *fatbin, const unsigned char *expected_uuid, const Params *params,
                           const Outline *shapes, const Vec2 *points, const Pose *input,
                           const Pair *pairs, Pose *best, Score *scores, float budget_ms, Stats *stats) {
    Timer timer{Clock::now(), *stats};
    Params p = *params;
    if (p.kinds < 1 || p.kinds > 512 || p.pieces < 1 || p.pieces > 4096 || p.points < 1 ||
        p.points > 1000000 || p.pairs < 1 || p.pairs > 250000 || p.cells < 0 || p.cells > 32000000 ||
        p.lanes < 1 || p.lanes > 64 || p.steps < 1 || p.steps > 32768 ||
        !(p.travel >= 4.f && p.travel <= 100.f))
        return -5;
    size_t bytes;
    plan(p, 0, bytes);
    stats->workspace = bytes;
    if (bytes > 160u * 1024 * 1024)
        return -5;
    Library lib;
    Context ctx{nullptr, nullptr};
    CUmodule mod;
    int opened = open_device(lib, ctx, mod, fatbin, expected_uuid, bytes, timer, budget_ms, stats);
    if (opened)
        return opened;
    LOAD(cuModuleGetFunction);
    LOAD(cuMemAlloc_v2);
    LOAD(cuMemFree_v2);
    LOAD(cuMemsetD8_v2);
    LOAD(cuMemcpyHtoD_v2);
    LOAD(cuMemcpyDtoH_v2);
    LOAD(cuLaunchKernel);
    LOAD(cuCtxSynchronize);
    CUfunction field, init, collisions, update;
    CHECK(cuModuleGetFunction(&field, mod, "field"));
    CHECK(cuModuleGetFunction(&init, mod, "initialize"));
    CHECK(cuModuleGetFunction(&collisions, mod, "collisions"));
    CHECK(cuModuleGetFunction(&update, mod, "update"));
    DeviceBuffer memory{0, cuMemFree_v2};
    CHECK(cuMemAlloc_v2(&memory.ptr, bytes));
    Workspace w = plan(p, memory.ptr, bytes);
    CHECK(cuMemcpyHtoD_v2(CUdeviceptr(w.shape), shapes, p.kinds * sizeof(Outline)));
    CHECK(cuMemcpyHtoD_v2(CUdeviceptr(w.vertex), points, p.points * sizeof(Vec2)));
    CHECK(cuMemcpyHtoD_v2(CUdeviceptr(w.input), input, p.pieces * sizeof(Pose)));
    CHECK(cuMemcpyHtoD_v2(CUdeviceptr(w.pair), pairs, p.pairs * sizeof(Pair)));
    CHECK(cuMemsetD8_v2(CUdeviceptr(w.best), 0, p.lanes * p.pieces * sizeof(Pose)));
    CHECK(cuMemsetD8_v2(CUdeviceptr(w.pressure), 0, p.lanes * p.pairs * sizeof(float)));
    int step = 0;
    void *args[] = {&p, &w, &step};
    int biggest = 0;
    for (int i = 0; i < p.kinds; i++)
        biggest = std::max(biggest, shapes[i].nx * shapes[i].ny);
    if (timer.elapsed() >= budget_ms)
        return -4;
    if (biggest > 0)
        CHECK(cuLaunchKernel(field, (biggest + 255) / 256, p.kinds, 1, 256, 1, 1, 0, nullptr, args,
                             nullptr));
    CHECK(
        cuLaunchKernel(init, (p.pieces + 127) / 128, p.lanes, 1, 128, 1, 1, 0, nullptr, args, nullptr));
    CHECK(cuCtxSynchronize());
    stats->setup_ms = timer.elapsed();
    while (step < p.steps && timer.elapsed() < budget_ms) {
        int end = std::min(step + 32, p.steps);
        for (; step < end; step++) {
            CHECK(cuLaunchKernel(collisions, (p.pairs + 3) / 4, p.lanes, 1, 128, 1, 1, 0, nullptr, args,
                                 nullptr));
            CHECK(cuLaunchKernel(update, p.lanes, 1, 1, 256, 1, 1, 0, nullptr, args, nullptr));
        }
        // The synchronous readback also waits for the preceding kernels
        // in this private context. Only copy the compact scores each round.
        CHECK(cuMemcpyDtoH_v2(scores, CUdeviceptr(w.score), p.lanes * sizeof(Score)));
        stats->steps = step;
        // Hand a plausible improvement straight back for independent validation.
        for (int lane = 0; lane < p.lanes; lane++)
            if (scores[lane].worst < 0.01f) {
                end = 0;
                break;
            }
        if (!end)
            break;
    }
    if (!step)
        return -4;
    CHECK(cuMemcpyDtoH_v2(best, CUdeviceptr(w.best), p.lanes * p.pieces * sizeof(Pose)));
    return 0;
}

extern "C" int iu_slots(const void *image, const unsigned char *uuid, const SlotBatch *args,
                        const Interval *initial, const int *lengths, const Form *forms,
                        const Section *sections, const Pick *order, Result *placements, float budget_ms,
                        Stats *stats) {
    Timer timer{Clock::now(), *stats};
    SlotBatch p = *args;
    if (p.rows < 1 || p.rows > 2048 || p.width < 1 || p.width >= 65535 || p.capacity < 1 ||
        p.capacity > 192 || p.layouts < 1 || p.layouts > 384 || p.objects < 1 || p.objects > 1536 ||
        p.variants < 1 || p.variants > 1024 || p.spans < 1 || p.spans > 1024 * 1024 || p.rotations < 1 ||
        p.rotations > 16 || p.solid < 0 || p.solid >= p.layouts)
        return -5;
    const int boards = p.solid ? 2 : 1;
    for (int y = 0; y < p.rows * boards; y++) {
        const int row = y % p.rows, offset = (y / p.rows) * p.rows * p.capacity;
        if (lengths[y] < 0 || lengths[y] > p.capacity)
            return -5;
        unsigned last = 0;
        for (int i = 0; i < lengths[y]; i++) {
            Interval g = initial[offset + i * p.rows + row];
            if (g.r > p.width || g.l >= g.r || g.l < last)
                return -5;
            last = g.r;
        }
    }
    for (int i = 0; i < p.variants; i++) {
        const Form m = forms[i];
        if (m.start < 0 || m.height < 1 || m.height > p.rows || m.start > p.spans - m.height ||
            m.width < 1 || m.width > p.width)
            return -5;
        bool marked[2048] = {};
        for (int j = 0; j < m.height; j++) {
            Section s = sections[m.start + j];
            if (s.l >= s.r || s.r > m.width || s.dy >= m.height || marked[s.dy])
                return -5;
            if (s.pocket) {
                const int pos = m.start + j + int(s.pocket);
                if (pos >= p.spans)
                    return -5;
                const Section q = sections[pos];
                if (q.dy != s.dy || q.pocket || q.l <= s.l || q.l >= q.r || q.r >= s.r)
                    return -5;
            }
            marked[s.dy] = true;
        }
    }
    for (int i = 0; i < p.objects * p.layouts; ++i) {
        Pick k = order[i];
        if (k.count == 0 || k.count > p.rotations || k.first > p.variants - k.count)
            return -5;
    }
    size_t bytes = 0;
    auto plan = [&](CUdeviceptr root) {
        bytes = 0;
        Plan m;
        const size_t s = p.rows * p.capacity, n = p.layouts * p.objects;
        m.init = reserve<Interval>(root, bytes, s * boards);
        m.gaps = reserve<Interval>(root, bytes, s * p.layouts);
        m.init_len = reserve<int>(root, bytes, p.rows * boards);
        m.length = reserve<int>(root, bytes, p.rows * p.layouts);
        m.forms = reserve<Form>(root, bytes, p.variants);
        m.slices = reserve<Section>(root, bytes, p.spans);
        m.order = reserve<Pick>(root, bytes, n);
        m.lower = reserve<uint32_t>(root, bytes, p.rows * p.layouts * p.rotations);
        m.result = reserve<Result>(root, bytes, n);
        return m;
    };
    plan(0);
    stats->workspace = bytes;
    if (bytes > 160u * 1024 * 1024)
        return -5;
    Library lib;
    Context ctx{nullptr, nullptr};
    CUmodule mod;
    int rc = open_device(lib, ctx, mod, image, uuid, bytes, timer, budget_ms, stats);
    if (rc)
        return rc;
    LOAD(cuModuleGetFunction);
    LOAD(cuMemAlloc_v2);
    LOAD(cuMemFree_v2);
    LOAD(cuMemsetD8_v2);
    LOAD(cuMemcpyHtoD_v2);
    LOAD(cuMemcpyDtoH_v2);
    LOAD(cuLaunchKernel);
    LOAD(cuCtxSynchronize);
    CUfunction prepare, fill;
    CHECK(cuModuleGetFunction(&prepare, mod, "prepare_slots"));
    CHECK(cuModuleGetFunction(&fill, mod, "fill_slots"));
    DeviceBuffer storage{0, cuMemFree_v2};
    CHECK(cuMemAlloc_v2(&storage.ptr, bytes));
    Plan w = plan(storage.ptr);
    const size_t n = p.layouts * p.objects;
    CHECK(cuMemcpyHtoD_v2(CUdeviceptr(w.init), initial, p.rows * p.capacity * boards * sizeof(Interval)));
    CHECK(cuMemcpyHtoD_v2(CUdeviceptr(w.init_len), lengths, p.rows * boards * sizeof(int)));
    CHECK(cuMemcpyHtoD_v2(CUdeviceptr(w.forms), forms, p.variants * sizeof(Form)));
    CHECK(cuMemcpyHtoD_v2(CUdeviceptr(w.slices), sections, p.spans * sizeof(Section)));
    CHECK(cuMemcpyHtoD_v2(CUdeviceptr(w.order), order, n * sizeof(Pick)));
    CHECK(cuMemsetD8_v2(CUdeviceptr(w.result), 0, n * sizeof(Result)));
    int begin = 0, end = 0;
    void *params[] = {&p, &w, &begin, &end};
    CHECK(cuLaunchKernel(prepare, (p.rows * p.capacity + 255) / 256, p.layouts, 1, 256, 1, 1, 0, nullptr,
                         params, nullptr));
    CHECK(cuCtxSynchronize());
    stats->setup_ms = timer.elapsed();
    while (begin < p.objects && timer.elapsed() < budget_ms) {
        end = std::min(p.objects, begin + 12);
        CHECK(cuLaunchKernel(fill, p.layouts, 1, 1, 256, 1, 1, 0, nullptr, params, nullptr));
        CHECK(cuCtxSynchronize());
        stats->steps = end;
        begin = end;
    }
    if (begin < p.objects)
        return -4;
    CHECK(cuMemcpyDtoH_v2(placements, CUdeviceptr(w.result), n * sizeof(Result)));
    return 0;
}
