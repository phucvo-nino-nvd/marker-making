// Driver setup diagnostic on a dedicated, single-visible-device allocation.
// Build with C++17 and -ldl, without -lcuda (the loader lifetime is measured).
#include <cuda.h>
#include <dlfcn.h>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <vector>

#if CUDA_VERSION >= 13000
extern "C" CUresult CUDAAPI cuCtxCreate_v2(CUcontext *, unsigned int, CUdevice);
#endif

namespace {
using Clock = std::chrono::steady_clock;
double ms(Clock::time_point a, Clock::time_point b) {
    return std::chrono::duration<double, std::milli>(b - a).count();
}

// On errors, clean up in the same order as on the measured path.
struct Lease {
    void *lib;
    CUcontext ctx = nullptr;
    decltype(&cuCtxDestroy_v2) destroy = nullptr;
    ~Lease() {
        if (ctx) destroy(ctx);
        if (lib) dlclose(lib);
    }
};

#define LOAD(name)                                                                         \
    auto name = reinterpret_cast<decltype(&::name)>(dlsym(lease.lib, #name));             \
    if (!name) {                                                                          \
        std::fprintf(stderr, "cannot resolve %s\n", #name);                               \
        return false;                                                                     \
    }
#define CHECK(call)                                                                       \
    do {                                                                                  \
        CUresult rc = (call);                                                             \
        if (rc != CUDA_SUCCESS) {                                                         \
            std::fprintf(stderr, "%s failed with CUresult %d\n", #call, int(rc));         \
            return false;                                                                 \
        }                                                                                 \
    } while (0)

bool probe(const void *fatbin, int repeat, bool nodelete) {
    const int flags = RTLD_NOW | RTLD_LOCAL | (nodelete ? RTLD_NODELETE : 0);
    const auto start = Clock::now();
    Lease lease{dlopen("libcuda.so.1", flags)};
    if (!lease.lib) {
        std::fprintf(stderr, "dlopen failed: %s\n", dlerror());
        return false;
    }
    const auto opened = Clock::now();
    LOAD(cuInit);
    LOAD(cuDeviceGetCount);
    LOAD(cuDeviceGet);
    LOAD(cuDeviceGetUuid_v2);
    LOAD(cuCtxCreate_v2);
    LOAD(cuCtxDestroy_v2);
    LOAD(cuMemGetInfo_v2);
    LOAD(cuModuleLoadData);
    const auto resolved = Clock::now();
    CHECK(cuInit(0));
    const auto initialized = Clock::now();
    int count = 0;
    CHECK(cuDeviceGetCount(&count));
    if (count != 1) {
        std::fprintf(stderr, "expected one visible CUDA device, got %d\n", count);
        return false;
    }
    CUdevice device;
    CUuuid uuid;
    CHECK(cuDeviceGet(&device, 0));
    CHECK(cuDeviceGetUuid_v2(&uuid, device));
    const auto selected = Clock::now();
    lease.destroy = cuCtxDestroy_v2;
    CHECK(cuCtxCreate_v2(&lease.ctx, CU_CTX_SCHED_BLOCKING_SYNC, device));
    const auto created = Clock::now();
    size_t available, total;
    CHECK(cuMemGetInfo_v2(&available, &total));
    const auto queried = Clock::now();
    CUmodule module;
    CHECK(cuModuleLoadData(&module, fatbin));
    const auto loaded = Clock::now();
    // Destroying the private context also unloads its module.
    CUcontext ctx = lease.ctx;
    lease.ctx = nullptr;
    CHECK(cuCtxDestroy_v2(ctx));
    const auto destroyed = Clock::now();
    void *lib = lease.lib;
    lease.lib = nullptr;
    if (dlclose(lib) != 0) {
        std::fprintf(stderr, "dlclose failed: %s\n", dlerror());
        return false;
    }
    const auto closed = Clock::now();
    std::printf("{\"repeat\":%d,\"nodelete\":%s,\"dlopen_ms\":%.6f,\"dlsym_ms\":%.6f,"
                "\"init_ms\":%.6f,\"device_ms\":%.6f,\"ctx_create_ms\":%.6f,"
                "\"mem_info_ms\":%.6f,\"module_load_ms\":%.6f,\"ctx_destroy_ms\":%.6f,"
                "\"dlclose_ms\":%.6f,\"total_ms\":%.6f}\n",
                repeat, nodelete ? "true" : "false", ms(start, opened), ms(opened, resolved),
                ms(resolved, initialized), ms(initialized, selected), ms(selected, created),
                ms(created, queried), ms(queried, loaded), ms(loaded, destroyed),
                ms(destroyed, closed), ms(start, closed));
    return std::fflush(stdout) == 0;
}
} // namespace

int main(int argc, char **argv) {
    if ((argc != 2 && argc != 3) || (argc == 3 && std::strcmp(argv[2], "--nodelete"))) {
        std::fprintf(stderr, "usage: %s PATH_TO_FATBIN [--nodelete]\n", argv[0]);
        return 2;
    }
    std::ifstream file(argv[1], std::ios::binary | std::ios::ate);
    const std::streamoff bytes = file.tellg();
    if (bytes <= 0) {
        std::fprintf(stderr, "cannot open nonempty fatbin: %s\n", argv[1]);
        return 2;
    }
    std::vector<char> fatbin(static_cast<size_t>(bytes));
    if (!file.seekg(0).read(fatbin.data(), bytes)) {
        std::fprintf(stderr, "cannot read fatbin: %s\n", argv[1]);
        return 2;
    }
    for (int i = 0; i < 8; ++i)
        if (!probe(fatbin.data(), i, argc == 3)) return 1;
    return 0;
}
