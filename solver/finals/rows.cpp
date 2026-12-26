#include "rows.hpp"

extern "C" iu::Tables *rows_create(double width, int n, const int *counts, const double *points) {
    try {
        auto table = std::make_unique<iu::Tables>(width);
        for (int i = 0; i < n; ++i) {
            table->add(points, counts[i]);
            points += 2 * counts[i];
        }
        return table.release();
    } catch (...) { return nullptr; }
}

extern "C" void rows_destroy(iu::Tables *table) { delete table; }

extern "C" double rows_pack(iu::Tables *table, int n, const int *items, uint64_t seed,
                            int style, int levels, double seconds, double *poses) {
    if (!table || n < 4 || n > 590 || seconds <= 0) return 0;
    try {
        iu::Search search(*table, n, items, nullptr, seed, seconds);
        double stats[16]{};
        auto layout = style == 64 ? iu::polish(search, iu::Insertion(search).construct(4, levels), 6)
                                  : iu::row_layout(search, levels, style == 17, stats);
        if (int(layout.size()) != n || !search.feasible(layout)) return 0;
        double length = iu::Search::length(layout);
        if (stats[8] > 0)
            table->follow.observe(stats[9] / stats[8], length / stats[8]);
        for (int i = 0; i < n; ++i) {
            auto low = layout[i].p - layout[i].half;
            poses[3*i] = low.x;
            poses[3*i+1] = low.y;
            poses[3*i+2] = (layout[i].id & 1) * 180;
        }
        return length;
    } catch (...) { return 0; }
}
