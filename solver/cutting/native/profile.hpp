#pragma once
// Outer configuration-space envelopes for two fixed-orientation polygons.
// A half-turn is negation about the box centre. Thus every right-facing
// separation graph for A - B can reuse the graph for (-B) - (-A).
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <memory>
#include <stdexcept>
#include <unordered_map>
#include <utility>
#include <vector>

namespace iu {
using std::vector;
constexpr double INF = std::numeric_limits<double>::infinity();
constexpr double EPS = 1e-8;

struct V {
    double x, y;
    V operator+(V b) const { return {x+b.x, y+b.y}; }
    V operator-(V b) const { return {x-b.x, y-b.y}; }
    V operator*(double a) const { return {x*a, y*a}; }
    V operator-() const { return {-x,-y}; }
    V swapped() const { return {y,x}; }
    double dot(V b) const { return x*b.x+y*b.y; }
    double norm2() const { return dot(*this); }
    double cross(V b) const { return x*b.y-y*b.x; }
};

struct Shape {
    V half{};
    double area = 0;
    vector<V> ring;

    Shape(const double *p, int n, bool turn, bool vertical) {
        if (n < 3) throw std::invalid_argument("vertices");
        V lo{INF, INF}, hi{-INF, -INF};
        for (int i=0; i<n; ++i) {
            V v{p[2*i], p[2*i+1]};
            if (!(std::isfinite(v.x) && std::isfinite(v.y))) throw std::invalid_argument("coordinates");
            if (vertical) v = v.swapped();
            lo.x = std::min(lo.x,v.x);
            lo.y = std::min(lo.y,v.y);
            hi.x = std::max(hi.x,v.x);
            hi.y = std::max(hi.y,v.y);
            if (ring.empty() || (ring.back()-v).norm2() > 0) ring.push_back(v);
        }
        if ((ring.front()-ring.back()).norm2()==0) ring.pop_back();
        if (ring.size()<3) throw std::invalid_argument("collapsed");
        half = (hi-lo)*0.5;
        for (V& v: ring) v = ((v-lo)-half)*(turn?-1.:1.);
        V last = ring.back();
        for (V v: ring) {
            area += last.cross(v);
            last = v;
        }
        if (area < 0) std::reverse(ring.begin(),ring.end());
        area = 0.5*std::abs(area);
        if (!(area>0) || !std::isfinite(area)) throw std::invalid_argument("area");
    }
};

struct Segment {
    double lo, hi, x0, x1, slope;
    Segment(double y0, double y1, double a, double b) :
        lo(y0), hi(y1), x0(a), x1(b), slope((b-a)/(y1-y0)) {}
    double x(double y) const {
        return x0 + (y-lo)*slope;
    }
};

// Given the y-coordinate of a point in the Minkowski sum A + B, its
// greatest possible x lies on an edge of A plus a vertex of B or vice
// versa. Only counterclockwise edges directed upwards can face right.
// In the interior of an edge a supporting vertex must maximize its
// projection onto that edge's outward normal at least locally.
inline void candidates(const Shape& a, const Shape& b, vector<Segment>& segments) {
    V p = a.ring.back();
    for (V q: a.ring) {
        if (q.y - p.y > 1e-11) {
            V n{q.y-p.y,p.x-q.x};
            auto count = b.ring.size();
            V before = b.ring.back();
            for (size_t k=0; k<count; ++k) {
                V v = b.ring[k];
                V after = b.ring[k+1 == count ? 0 : k+1];
                if (n.dot(before-v) <= 1e-8 && n.dot(after-v) <= 1e-8)
                    segments.emplace_back(p.y+v.y,q.y+v.y,p.x+v.x,q.x+v.x);
                before = v;
            }
        }
        p = q;
    }
}

// The older hint experiment reads first[] directly rather than via index().
// Keep its full-width table if the flags are combined.
#if defined(IU_C_PACK) && !defined(IU_ENERGY_HINT)
struct alignas(64) Profile {
#else
struct Profile {
#endif
    static constexpr int BINS = 64;
    vector<Segment> segments;
#if !defined(IU_C_PACK) || defined(IU_ENERGY_HINT)
    std::array<unsigned, BINS> first{};
#endif
    double half = 0, scale = 0;
#if defined(IU_C_PROJ) || defined(IU_C_CPU)
    // Bounds for the residual of the projection, not the interpolated
    // profile used to decide whether the point is inside.
    double min_endpoint=INF, min_dx=0.;
    bool may_improve(double x,double best) const {
        // Match edge()'s operation order. For any t in [0,1],
        // (x-x0)-(x1-x0)*t <= (x-min_endpoint)-min_dx, also in f64.
        // A ledge's clamped x is >= min_endpoint. Equality cannot win.
        const double upper=(x-min_endpoint)-min_dx;
        return !(upper<0. && upper*upper>=best);
    }
#endif
#if defined(IU_C_PACK) && !defined(IU_ENERGY_HINT)
    // With the two projection bounds, the vector header, geometry and last
    // index occupy one 64-byte line on x86-64. The bin table occupies another.
    size_t last_segment=0;
    static constexpr unsigned wide=255;
    alignas(64) std::array<std::uint8_t,BINS> first{};
#endif
    // This graph fills horizontal cavities of the Minkowski sum. The
    // omitted feasible placements cannot introduce false feasible ones.
    Profile(const Shape& a, const Shape& b) {
        half = a.half.y + b.half.y;
        scale = BINS/(2*half);
        vector<Segment> lines;
        candidates(a,b,lines);
        if (&a != &b) candidates(b,a,lines);
        std::sort(lines.begin(),lines.end(),[](const Segment& l,const Segment& r) {
            return l.lo<r.lo;
        });
        vector<double> events;
        events.reserve(lines.size()*2+2);
        events.push_back(-half);
        events.push_back(half);
        for (const Segment& s: lines) {
            events.push_back(s.lo);
            events.push_back(s.hi);
        }
        std::sort(events.begin(),events.end());
        vector<int> active;
        size_t next = 0;
        int last = -1;
        for (size_t e=1; e<events.size(); ++e) {
            double lo = events[e-1], hi = events[e];
            if (hi-lo <= 1e-10) continue;
            while (next < lines.size() && lines[next].lo <= lo)
                active.push_back(int(next++));
            active.erase(std::remove_if(active.begin(), active.end(), [&](int j) {
                return lines[j].hi <= lo;
            }),active.end());
            if (active.empty()) {
                // Numerical degeneracy in a sweep. A conservative box still
                // supplies a valid proposal, verified later on the input.
                segments.clear();
                double width = a.half.x+b.half.x;
                segments.emplace_back(-half,half,width,width);
                break;
            }
            // Trace the upper envelope between events, switching to the
            // next steeper line exactly at a crossing. Rejoin collinear runs.
            int k = active.front();
            for (int j: active) {
                double gain = lines[j].x(lo) - lines[k].x(lo);
                if (gain > 1e-10 || (gain >= -1e-10 && lines[j].slope>lines[k].slope)) k=j;
            }
            while (lo < hi) {
                const auto& winner = lines[k];
                double to = hi;
                int change = -1;
                for (int j: active) {
                    if (lines[j].slope <= winner.slope || lines[j].x(to) <= winner.x(to)+1e-11)
                        continue;
                    double t = (winner.x(lo) - lines[j].x(lo))/(lines[j].slope - winner.slope);
                    to = std::clamp(lo+t, lo, to);
                    change = j;
                }
                if (to > lo) {
                    if (k == last) {
                        segments.back().hi = to;
                        segments.back().x1 = winner.x(to);
                    } else {
                        segments.emplace_back(lo,to,winner.x(lo),winner.x(to));
                        segments.back().slope = winner.slope;
                        last = k;
                    }
                }
                if (change == -1) break;
                lo = to;
                k = change;
            }
        }
        if (segments.empty()) throw std::invalid_argument("narrow profile");
#if defined(IU_C_PROJ) || defined(IU_C_CPU)
        for (const auto& s:segments) {
            min_endpoint=std::min(min_endpoint,std::min(s.x0,s.x1));
            min_dx=std::min(min_dx,s.x1-s.x0);
        }
#endif
#if defined(IU_C_PACK) && !defined(IU_ENERGY_HINT)
        last_segment=segments.size()-1;
#endif
        unsigned j = 0;
        for (int i=0; i<BINS; ++i) {
            double y = i/scale - half;
            while (j+1 < segments.size() && segments[j].hi < y) ++j;
#if defined(IU_C_PACK) && !defined(IU_ENERGY_HINT)
            first[i]=static_cast<std::uint8_t>(std::min(j,wide));
#else
            first[i] = j;
#endif
        }
    }

    unsigned index(double y) const {
        int cell = std::clamp(int((y+half)*scale), 0, BINS-1);
        unsigned i = first[cell];
#if defined(IU_C_PACK) && !defined(IU_ENERGY_HINT)
        if (i==wide) {
            // Restore the uncompressed bin's starting index, even if rounding
            // placed y just below its cell boundary. Construction uses <,
            // whereas the subsequent point query must use <= at ledges.
            const double cut=cell/scale-half;
            while (i<last_segment && segments[i].hi<cut) ++i;
        }
        while (i<last_segment && segments[i].hi<=y) ++i;
#else
        while (i+1 < segments.size() && segments[i].hi <= y) ++i;
#endif
        return i;
    }
    double x(double y) const {
        return segments[index(y)].x(y);
    }
};

struct Band {
    const Profile* right;
    const Profile* left;  // negated at -y
    double hi(double y) const { return right->x(y); }
    double lo(double y) const { return -left->x(-y); }
};

struct Catalogue {
    double W;
    vector<Shape> shapes[2];
    std::unordered_map<uint64_t,std::unique_ptr<Profile>> cache;
    explicit Catalogue(double width):W(width) {
        if (!(W>0 && std::isfinite(W))) throw std::invalid_argument("strip width");
    }
    void add(const double *p, int n) {
        for (int vertical:{0,1})
            for (int turn:{0,1})
                shapes[vertical].emplace_back(p,n,turn,vertical);
    }
    const Profile *profile(int a, int b, bool vertical) {
        if (a > b) std::swap(a,b);
        uint64_t key = ((uint64_t(a)*shapes[0].size()+b)<<1) + vertical;
        auto& entry = cache[key];
        if (!entry) entry = std::make_unique<Profile>(shapes[vertical].at(a),shapes[vertical].at(b));
        return entry.get();
    }
    Band band(int i, int j, bool vertical=false) {
        return {profile(i,j^1,vertical), profile(j,i^1,vertical)};
    }
};
} // namespace iu
