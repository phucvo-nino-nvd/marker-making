// Byte-for-byte regression test for two slots.fatbin files. Run on one idle GPU.
// From the repo root with CUDA_HOME set, CUDA_VISIBLE_DEVICES set to a full
// GPU UUID and both fatbins built with the same toolkit and architecture:
// c++ -std=c++17 -O2 -I"$CUDA_HOME/include" -Isolver/cuda perf/cuda/slots_diff.cpp solver/cuda/launch.cpp -ldl -o /tmp/slots_diff
// /tmp/slots_diff /path/to/baseline/slots.fatbin /path/to/cache/slots.fatbin
#include "model.h"
#include "slots.h"
#include <algorithm>
#include <charconv>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <vector>

extern "C" int iu_slots(const void *, const unsigned char *, const SlotBatch *, const Interval *,
                        const int *, const Form *, const Section *, const Pick *, Result *, float, Stats *);

static std::vector<char> read_image(const char *path) {
    std::ifstream input(path, std::ios::binary);
    if (!input)
        throw std::runtime_error(path);
    return {std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>()};
}

static void check(const unsigned char *uuid, const char *baseline, const char *cache,
                  int rows, int width, int capacity) {
    // Both solid and pocket-aware masks, all four scoring rules, three launches.
    SlotBatch p{rows, width, capacity, 8, 29, 2, 4, 2, 4};
    Form forms[] = {{0, 2, 13}, {3, 1, 7}};
    Section spans[] = {{0, 13, 1, 2}, {2, 10, 0, 0}, {3, 8, 1, 0}, {0, 7, 0, 0}};
    std::vector<Pick> order(p.objects * p.layouts);
    for (int i = 0; i < int(order.size()); ++i) {
        int k = i % p.objects;
        order[i] = {uint16_t(k >= 20), uint16_t(k >= 13 && k < 20 ? 2 : 1),
                    uint16_t((i / p.objects) * 3), uint16_t(k + 1)};
    }
    std::vector<Interval> initial(2 * rows * capacity);
    std::vector<int> lengths(2 * rows);
    for (int b = 0; b < 2; ++b) {
        for (int y = 0; y < rows; ++y) {
            // Exercise the last few cache entries at the maximum allowed height.
            if ((rows == 2048 && y < rows - 5) || y % 7 == 0)
                continue;
            int n = lengths[b * rows + y] = std::min(capacity, 1 + (y + b) % 3);
            for (int j = 0; j < n; ++j)
                initial[(b * capacity + j) * rows + y] =
                    {uint16_t(j * 30), uint16_t(j + 1 == n ? width : j * 30 + 21)};
        }
    }
    auto run = [&](const char *image) {
        std::vector<Result> out(order.size());
        Stats stats{};
        int rc = iu_slots(image, uuid, &p, initial.data(), lengths.data(), forms, spans,
                          order.data(), out.data(), 10000.f, &stats);
        if (rc || stats.steps != p.objects)
            throw std::runtime_error("iu_slots failed, code=" + std::to_string(rc) +
                                     " line=" + std::to_string(stats.line));
        return out;
    };
    auto a = run(baseline), b = run(cache);
    if (std::memcmp(a.data(), b.data(), a.size() * sizeof(Result)))
        throw std::runtime_error("different placements at rows=" + std::to_string(rows));
    auto placed = std::count_if(a.begin(), a.end(), [](Result r) { return r.form != 0; });
    if (!placed || (capacity == 1 ? placed == int(a.size()) : placed != int(a.size())))
        throw std::runtime_error("fixture did not exercise expected occupancy");
    std::cout << "rows=" << rows << " capacity=" << capacity << " placed=" << placed
              << "/" << a.size() << " identical\n";
}

int main(int argc, char **argv) try {
    const char *visible = std::getenv("CUDA_VISIBLE_DEVICES");
    if (argc != 3 || !visible || std::strlen(visible) != 40 || std::strncmp(visible, "GPU-", 4))
        throw std::runtime_error("usage: CUDA_VISIBLE_DEVICES=GPU-<uuid> slots_diff baseline.fatbin cache.fatbin");
    unsigned char uuid[16]{};
    for (int i = 0, j = 4; i < 16; ++i) {
        if ((i == 4 || i == 6 || i == 8 || i == 10) && visible[j++] != '-')
            throw std::runtime_error("invalid GPU UUID");
        auto hex = std::from_chars(visible + j, visible + j + 2, uuid[i], 16);
        j += 2;
        if (hex.ec != std::errc{} || hex.ptr != visible + j)
            throw std::runtime_error("invalid GPU UUID");
    }
    auto a = read_image(argv[1]), b = read_image(argv[2]);
    if (a.empty() || b.empty() || a == b)
        throw std::runtime_error("expected two distinct nonempty fatbins");
    check(uuid, a.data(), b.data(), 5, 81, 1);
    check(uuid, a.data(), b.data(), 257, 127, 3);
    check(uuid, a.data(), b.data(), 2048, 65534, 192);
    return 0;
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
