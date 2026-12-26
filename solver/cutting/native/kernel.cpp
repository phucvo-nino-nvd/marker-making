#include "guided.hpp"
#include "rows.hpp"
#include "alns.hpp"
#include "compact4.hpp"

using namespace iu;

// The Python side owns shape arrays for the duration of these calls. No
// C++ exception may cross the C ABI. A rejected proposal leaves the previous
// checkpoint and the pure Python fallback available.
extern "C" {
int iu_search4_version() { return 1; }

void *iu_create(double width, int n, const int *counts, const double *points) {
    try {
        auto c=std::make_unique<Tables>(width);
        for (int i=0; i<n; ++i) {
            c->add(points,counts[i]);
            points+=2*counts[i];
        }
        return c.release();
    } catch (...) { return nullptr; }
}

void iu_destroy(void *ptr) { delete static_cast<Tables*>(ptr); }

int iu_search(void *ptr, int n, const int *data, const double *initial,
              uint64_t seed, int style, int levels, double seconds,
              double *out, double *stats) {
    try {
        if (!ptr || n<=0 || levels<=0 || style<0) return -1;
        auto& table=*static_cast<Tables*>(ptr);
        Search s(table,n,data,initial,seed,seconds);
        Insertion insert(s);
        Layout a;
        if (style == 17) {
            if (!initial || n>640) return -1;
            a=AdaptiveRepair(s).run(s.input,levels);
        } else if (style == 18) {
            if (!initial || n>256) return -1;
            a=compact4(s,levels);
        } else if (style == 16) {
            if (initial || n>600) return -1;
            a=row_layout(s,levels);
        } else if (style == 13) {
            if (!initial || n>2048) return -1;
            a=Guide(s).run(s.input,levels);
        } else if (style == 14) {
            if (!initial) return -1;
            a=Neighborhood(s).run(s.input,levels,true);
        } else if (style == 12) {
            if (!initial) return -1;
            a=Neighborhood(s).run(s.input,levels);
        } else if (style == 11) {
            if (!initial) return -1;
            a=reconcile(s,s.input,levels);
        } else if (style == 10) {
            if (!initial) return -1;
            a=polish(s,s.input,levels);
        } else {
            a=insert.construct(style%10,levels);
            if (style>=20) a=polish(s,a,style/10);
        }
        if (a.empty() || !s.feasible(a)) return 0;
        for (int i=0; i<n; ++i) {
            V low=a[i].p-a[i].half;
            out[3*i]=low.x;
            out[3*i+1]=low.y;
            out[3*i+2]=(a[i].id&1)*180.;
        }
        stats[0]=double(s.probes);
        stats[1]=double(s.pairs);
        stats[2]=double(table.cache.size());
        stats[3]=double(s.evals);
        return 1;
    } catch (...) { return -1; }
}
}
