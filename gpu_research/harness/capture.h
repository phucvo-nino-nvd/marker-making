// Embedded only in an instrumented, disposable copy of solver/cuda/launch.cpp.
// Trusted x86_64 Linux fixtures. Never print the captured geometry or environment.
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <unistd.h>

namespace research {
struct Block {
    const void *data;
    size_t bytes;
};
template <typename T> Block block(const T *data, size_t n = 1) {
    return {data, sizeof(T) * n};
}
template <size_t N>
void capture(const char *tag, const char *magic, std::atomic<unsigned> &counter,
             const Block (&parts)[N]) {
    const char *dir = std::getenv("IU_CAPTURE_DIR");
    if (!dir || !*dir) return;
    const char *arg = std::getenv("IU_CAPTURE_LIMIT");
    const int limit = arg ? std::atoi(arg) : 2;
    const unsigned id = counter.fetch_add(1);
    if (limit <= 0 || id >= unsigned(limit)) return;
    char path[4096];
    const int len = std::snprintf(path, sizeof(path), "%s/%s-%ld-%03u.iug",
                                  dir, tag, long(getpid()), id);
    if (len < 0 || size_t(len) >= sizeof(path)) {
        std::fprintf(stderr, "[capture] path too long\n");
        return;
    }
    FILE *file = std::fopen(path, "wbx");
    if (!file) {
        std::perror("[capture] cannot open new fixture");
        return;
    }
    bool ok = std::fwrite(magic, 1, 8, file) == 8;
    for (auto part : parts)
        ok = ok && std::fwrite(part.data, 1, part.bytes, file) == part.bytes;
    if (std::fclose(file) != 0 || !ok) {
        std::remove(path);
        std::fprintf(stderr, "[capture] write failed for %s\n", tag);
    } else {
        std::fprintf(stderr, "[capture] saved %s %u\n", tag, id);
    }
}
} // namespace research
