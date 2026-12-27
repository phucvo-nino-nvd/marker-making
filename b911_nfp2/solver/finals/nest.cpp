// 2D irregular strip packing core (Sparrow-style feasibility search).
//  * exact no-fit polygons (convex decomposition -> Minkowski sums -> union boundary)
//  * each NFP is baked in a grid: O(1) penetration depth + normal, exact near the boundary
//  * guided local search on weighted penetration depth + simultaneous contact relaxation
// Usage: nest <input.txt> <output.txt>
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <functional>
#include <immintrin.h>
#include <iostream>
#include <map>
#include <mutex>
#include <numeric>
#include <string>
#include <thread>
#include <vector>
using namespace std;
using Clock = chrono::steady_clock;
static Clock::time_point T0 = Clock::now();
static double now() { return chrono::duration<double>(Clock::now() - T0).count(); }

struct P { double x, y; };
static P operator+(P a, P b) { return {a.x + b.x, a.y + b.y}; }
static P operator-(P a, P b) { return {a.x - b.x, a.y - b.y}; }
static double cross(P a, P b) { return a.x * b.y - a.y * b.x; }
static double dot(P a, P b) { return a.x * b.x + a.y * b.y; }
static double len(P a) { return sqrt(dot(a, a)); }
using Poly = vector<P>;
static double sarea(const Poly& v) {
    double s = 0;
    for (size_t i = 0; i < v.size(); i++) s += cross(v[i], v[(i + 1) % v.size()]);
    return s / 2;
}

struct Rng {
    uint64_t s;
    explicit Rng(uint64_t seed) : s(seed * 0x9E3779B97F4A7C15ull + 0x1234567ull) { next(); next(); }
    uint64_t next() { s ^= s << 13; s ^= s >> 7; s ^= s << 17; return s; }
    double u() { return (next() >> 11) * (1.0 / 9007199254740992.0); }
    double u(double a, double b) { return a + (b - a) * u(); }
    int i(int n) { return int(next() % uint64_t(n)); }
    double gauss() { return sqrt(-2 * log(u() + 1e-300)) * cos(6.283185307 * u()); }
};

// ---------------------------------------------------------------- geometry
static double distSeg(P p, P a, P b) {
    P d = b - a; double l2 = dot(d, d);
    double t = l2 > 0 ? clamp(dot(p - a, d) / l2, 0.0, 1.0) : 0;
    return len(p - P{a.x + t * d.x, a.y + t * d.y});
}

// Simplify so that the result CONTAINS the input (never shrinks): feasible stays feasible.
static bool segCross(P a, P b, P c, P d) {
    double d1 = cross(b - a, c - a), d2 = cross(b - a, d - a), d3 = cross(d - c, a - c), d4 = cross(d - c, b - c);
    return ((d1 > 0) != (d2 > 0)) && ((d3 > 0) != (d4 > 0));
}
static bool isSimple(const Poly& v) {
    int n = (int)v.size();
    for (int i = 0; i < n; i++)
        for (int j = i + 2; j < n; j++) {
            if (i == 0 && j == n - 1) continue;
            if (segCross(v[i], v[(i + 1) % n], v[j], v[(j + 1) % n])) return false;
        }
    return true;
}
static Poly simplifyOut(Poly v, double tol) {
    for (size_t i = 0; i < v.size() && v.size() > 3;) {
        if (len(v[(i + 1) % v.size()] - v[i]) < 1e-6) v.erase(v.begin() + (i + 1) % v.size()); else i++;
    }
    const Poly orig = v;
    while (v.size() > 4) {
        int n = (int)v.size(); double best = tol; int bi = -1, bk = 0; P bp{};
        for (int i = 0; i < n; i++) {
            P a = v[(i + n - 1) % n], b = v[i], c = v[(i + 1) % n], d = v[(i + 2) % n];
            if (cross(b - a, c - b) <= 1e-9) {  // reflex / collinear: drop b, area only grows
                double e = distSeg(b, a, c);
                for (auto& q : orig) {  // accumulated deviation stays bounded
                    double t = dot(q - a, c - a) / max(1e-12, dot(c - a, c - a));
                    if (t > 0 && t < 1) { double o = fabs(cross(c - a, q - a)) / len(c - a); if (o < 4 * tol) e = max(e, o); }
                }
                if (e < best) best = e, bi = i, bk = 1;
            } else if (cross(c - b, d - c) > 1e-9) {  // two convex corners b,c -> extend neighbours
                P u = b - a, w = c - d; double den = cross(u, w);
                if (fabs(den) < 1e-9) continue;
                double t = cross(c - b, w) / den;
                if (t <= 0) continue;
                P q{b.x + t * u.x, b.y + t * u.y};
                if (dot(q - c, w) < 0) continue;
                double e = distSeg(q, b, c);
                if (e < best) best = e, bi = i, bk = 2, bp = q;
            }
        }
        if (bi < 0) break;
        Poly t = v;
        if (bk == 1) t.erase(t.begin() + bi);
        else { t[bi] = bp; t.erase(t.begin() + (bi + 1) % n); }
        if (!isSimple(t)) break;
        v = t;
    }
    return v;
}

static bool inTri(P p, P a, P b, P c) {
    return cross(b - a, p - a) >= -1e-12 && cross(c - b, p - b) >= -1e-12 && cross(a - c, p - c) >= -1e-12;
}
static vector<Poly> convexParts(const Poly& v) {
    int n = (int)v.size(); vector<int> id(n); iota(id.begin(), id.end(), 0);
    vector<vector<int>> parts;
    while (id.size() > 3) {
        int m = (int)id.size(), pick = -1; double bq = -1;
        for (int i = 0; i < m; i++) {
            P a = v[id[(i + m - 1) % m]], b = v[id[i]], c = v[id[(i + 1) % m]];
            double cr = cross(b - a, c - b);
            if (cr <= 1e-9) continue;
            bool ok = true;
            for (int k = 0; k < m && ok; k++) {
                if (k == i || k == (i + 1) % m || k == (i + m - 1) % m) continue;
                P q = v[id[k]];
                if (len(q - a) < 1e-9 || len(q - b) < 1e-9 || len(q - c) < 1e-9) continue;
                if (inTri(q, a, b, c)) ok = false;
            }
            if (!ok) continue;
            double q = cr / (dot(b - a, b - a) + dot(c - b, c - b) + dot(a - c, a - c));
            if (q > bq) bq = q, pick = i;
        }
        if (pick < 0) {  // only degenerate ears left: drop flattest vertex
            double b2 = 1e300;
            for (int i = 0; i < m; i++) {
                double cr = fabs(cross(v[id[i]] - v[id[(i + m - 1) % m]], v[id[(i + 1) % m]] - v[id[i]]));
                if (cr < b2) b2 = cr, pick = i;
            }
            id.erase(id.begin() + pick); continue;
        }
        parts.push_back({id[(pick + m - 1) % m], id[pick], id[(pick + 1) % m]});
        id.erase(id.begin() + pick);
    }
    if (id.size() == 3 && cross(v[id[1]] - v[id[0]], v[id[2]] - v[id[1]]) > 1e-9) parts.push_back(id);
    // Hertel-Mehlhorn merge
    for (bool ch = true; ch;) {
        ch = false;
        for (size_t a = 0; a < parts.size() && !ch; a++)
            for (size_t b = a + 1; b < parts.size() && !ch; b++) {
                auto &A = parts[a], &B = parts[b]; int na = (int)A.size(), nb = (int)B.size();
                for (int i = 0; i < na && !ch; i++)
                    for (int j = 0; j < nb && !ch; j++)
                        if (A[i] == B[(j + 1) % nb] && A[(i + 1) % na] == B[j]) {
                            vector<int> m;
                            for (int k = 0; k < na; k++) m.push_back(A[(i + 1 + k) % na]);
                            for (int k = 1; k < nb - 1; k++) m.push_back(B[(j + 1 + k) % nb]);
                            int nm = (int)m.size(); bool cv = true;
                            for (int k = 0; k < nm && cv; k++)
                                if (cross(v[m[(k + 1) % nm]] - v[m[k]], v[m[(k + 2) % nm]] - v[m[(k + 1) % nm]]) < 0) cv = false;
                            if (cv) { A = m; parts.erase(parts.begin() + b); ch = true; }
                        }
            }
    }
    vector<Poly> r;
    for (auto& p : parts) { Poly q; for (int i : p) q.push_back(v[i]); r.push_back(q); }
    return r;
}
static Poly minkowski(Poly a, Poly b) {
    auto rot = [](Poly& p) {
        size_t k = 0;
        for (size_t i = 1; i < p.size(); i++) if (p[i].y < p[k].y || (p[i].y == p[k].y && p[i].x < p[k].x)) k = i;
        rotate(p.begin(), p.begin() + k, p.end());
    };
    rot(a); rot(b);
    size_t i = 0, j = 0, n = a.size(), m = b.size(); Poly r;
    while (i < n || j < m) {
        r.push_back(a[i % n] + b[j % m]);
        double c = i >= n ? -1 : j >= m ? 1 : cross(a[(i + 1) % n] - a[i], b[(j + 1) % m] - b[j]);
        if (c >= 0 && i < n) i++;
        if (c <= 0 && j < m) j++;
    }
    return r;
}

// ---------------------------------------------------------------- shapes & NFP field
struct Shape { Poly v; vector<Poly> parts, neg; double hw, hh, area, cx, cy, minDim; };
static vector<Shape> S;
static double W;
static constexpr double CLEAR = 0.0006; // clearance proven in double precision by verify(), mm (> 0.002 after JSON rounding)
static constexpr double GAP = 0.0008;    // clearance used by the float NFP fields; covers their ~2e-4 mm noise
static constexpr double EDGE = 0.0008;  // clearance to the fabric edges
static double LMAX = 1e18;              // internal cap on Layout::L (table length + EDGE)

struct Field {
    float ox = 0, oy = 0; int nx = 0, ny = 0;
    vector<uint32_t> cell;  // 0 outside | tag 1: deep (depth 14b @1/16mm, angle 16b) | tag 2: near, pool index
    vector<float> pool;     // [count, (ax,ay,ux,uy,len)*]
};
static const float H = getenv("HC") ? (float)atof(getenv("HC")) : 8.f, HI = 1.f / H;
static float COS[65536], SIN[65536];
static vector<Field> F;
static int NT;
static double envd(const char* k, double d) { const char* v = getenv(k); return v ? atof(v) : d; }
static atomic<uint64_t> EV{0}, SEPOK{0}, SEPBAD{0}, RELOK{0}, REJ{0};
static float LC = (float)envd("LC", 0.3), QP = (float)envd("QP", 0.25);
static int NC = (int)envd("NC", 60), NF = (int)envd("NF", 30), NOIMP = (int)envd("NOIMP", 80), STR = (int)envd("STR", 2);
static int KB = (int)envd("KB", 4), RLX = (int)envd("RLX", 1);
static constexpr float WCAP = 1e6f;
static float WUP = (float)envd("WUP", 2.0), WDN = (float)envd("WDN", 0.95);
static double DIS = envd("DIS", 1), STEP = envd("STEP", 0.001);
static double MNS = envd("MNS", 0.03);
static double ADOPT = envd("ADOPT", 0); 
static inline int fid(int a, int b, int rel) { return (b * (b + 1) / 2 + a) * 2 + rel; }  // a<=b

static void buildField(const Shape& A, const Shape& B, int rel, Field& f) {
    vector<Poly> pc; struct BB { double x0, y0, x1, y1; }; vector<BB> bb;
    for (auto& p : A.parts) for (auto& q : (rel ? B.parts : B.neg)) {
        pc.push_back(minkowski(p, q));
        BB b{1e18, 1e18, -1e18, -1e18};
        for (auto& c : pc.back()) b.x0 = min(b.x0, c.x), b.y0 = min(b.y0, c.y), b.x1 = max(b.x1, c.x), b.y1 = max(b.y1, c.y);
        bb.push_back(b);
    }
    // big parts first: they swallow most edges, so the clipping loop exits early
    { vector<int> o(pc.size()); iota(o.begin(), o.end(), 0); vector<double> ar; for (auto& q : pc) ar.push_back(sarea(q));
      sort(o.begin(), o.end(), [&](int a, int b) { return ar[a] > ar[b]; });
      vector<Poly> p2; vector<BB> b2; for (int i : o) p2.push_back(move(pc[i])), b2.push_back(bb[i]); pc.swap(p2); bb.swap(b2); }
    struct HP { double nx, ny, c; }; vector<vector<HP>> hp(pc.size());
    for (size_t j = 0; j < pc.size(); j++) for (size_t k = 0; k < pc[j].size(); k++) {
        P c = pc[j][k], w = pc[j][(k + 1) % pc[j].size()] - c; double l = len(w);
        if (l > 1e-9) hp[j].push_back({-w.y / l, w.x / l, (w.y * c.x - w.x * c.y) / l});
    }
    struct Seg { P a, u; double l; }; vector<Seg> sg; vector<pair<double, double>> iv;
    int K = (int)pc.size();
    for (int i = 0; i < K; i++) for (size_t e = 0; e < pc[i].size(); e++) {
        P a = pc[i][e], b = pc[i][(e + 1) % pc[i].size()], d = b - a; double L = len(d);
        if (L < 1e-9) continue;
        iv.clear(); bool full = false;
        double sx0 = min(a.x, b.x), sx1 = max(a.x, b.x), sy0 = min(a.y, b.y), sy1 = max(a.y, b.y);
        for (int j = 0; j < K && !full; j++) {
            if (j == i || bb[j].x0 >= sx1 || bb[j].x1 <= sx0 || bb[j].y0 >= sy1 || bb[j].y1 <= sy0) {
                if (j == i || bb[j].x0 > sx1 || bb[j].x1 < sx0 || bb[j].y0 > sy1 || bb[j].y1 < sy0) continue;
            }
            double t0 = 0, t1 = 1; bool out = false;
            for (const HP& h : hp[j]) {
                double da = h.nx * a.x + h.ny * a.y + h.c - 1e-7, db = h.nx * b.x + h.ny * b.y + h.c - 1e-7;
                if (da > 0 && db > 0) continue;
                if (da <= 0 && db <= 0) { out = true; break; }
                if (da < 0) t0 = max(t0, da / (da - db)); else if (db < 0) t1 = min(t1, da / (da - db));
                if (t0 >= t1) { out = true; break; }
            }
            if (out) continue;
            if (t0 <= 0 && t1 >= 1) full = true; else iv.push_back({t0, t1});
        }
        if (full) continue;
        sort(iv.begin(), iv.end());
        double t = 0; P u{d.x / L, d.y / L};
        auto emit = [&](double s, double e2) {
            if ((e2 - s) * L > 1e-6) sg.push_back({{a.x + d.x * s, a.y + d.y * s}, u, (e2 - s) * L});
        };
        for (auto& r : iv) { if (r.first > t) emit(t, r.first); t = max(t, r.second); }
        if (t < 1) emit(t, 1);
    }
    double hx = A.hw + B.hw, hy = A.hh + B.hh;
    f.ox = float(-hx - 0.5 * H); f.oy = float(-hy - 0.5 * H);
    f.nx = int(2 * hx / H) + 3; f.ny = int(2 * hy / H) + 3;
    f.cell.assign(size_t(f.nx) * f.ny, 0); f.pool.push_back(0);
    size_t ns = sg.size(), n8 = (ns + 7) & ~size_t(7); vector<float> ds(n8), so(n8 * 5, 0.f);
    float *ax = &so[0], *ay = ax + n8, *ux = ay + n8, *uy = ux + n8, *sl = uy + n8;
    for (size_t k = 0; k < n8; k++) { ax[k] = 1e9f; if (k < ns) ax[k] = (float)sg[k].a.x, ay[k] = (float)sg[k].a.y, ux[k] = (float)sg[k].u.x, uy[k] = (float)sg[k].u.y, sl[k] = (float)sg[k].l; }
    const double r = H * 0.70711 + GAP;
    for (int iy = 0; iy < f.ny; iy++) for (int ix = 0; ix < f.nx; ix++) {
        P c{f.ox + (ix + 0.5) * H, f.oy + (iy + 0.5) * H};
        double bd = 1e18; int bi = -1;
        const __m256 CX = _mm256_set1_ps((float)c.x), CY = _mm256_set1_ps((float)c.y), Z = _mm256_setzero_ps(); __m256 mn = _mm256_set1_ps(1e30f);
        for (size_t k = 0; k < n8; k += 8) {
            __m256 qx = _mm256_sub_ps(CX, _mm256_loadu_ps(ax + k)), qy = _mm256_sub_ps(CY, _mm256_loadu_ps(ay + k)), U = _mm256_loadu_ps(ux + k), V = _mm256_loadu_ps(uy + k);
            __m256 t = _mm256_max_ps(Z, _mm256_min_ps(_mm256_loadu_ps(sl + k), _mm256_fmadd_ps(qx, U, _mm256_mul_ps(qy, V))));
            __m256 ex = _mm256_fnmadd_ps(t, U, qx), ey = _mm256_fnmadd_ps(t, V, qy), d = _mm256_fmadd_ps(ex, ex, _mm256_mul_ps(ey, ey));
            _mm256_storeu_ps(&ds[k], d); mn = _mm256_min_ps(mn, d);
        }
        alignas(32) float mm[8]; _mm256_store_ps(mm, mn); float m1 = *min_element(mm, mm + 8);
        for (size_t k = 0; k < ns; k++) if (ds[k] == m1) { bi = (int)k; break; }
        bd = m1;
        if (bi < 0) continue;
        bd = sqrt(bd); uint32_t& o = f.cell[size_t(iy) * f.nx + ix];
        if (bd <= r) {
            o = (2u << 30) | (uint32_t)f.pool.size();
            size_t head = f.pool.size(); f.pool.push_back(0); int cnt = 0; double lim = (bd + 2 * r) * (bd + 2 * r);
            for (size_t k = 0; k < sg.size(); k++) if (ds[k] <= lim) {
                cnt++;
                for (double z : {sg[k].a.x, sg[k].a.y, sg[k].u.x, sg[k].u.y, sg[k].l}) f.pool.push_back((float)z);
            }
            f.pool[head] = (float)cnt;
        } else {
            bool in = false;
            for (int j = 0; j < K && !in; j++) {
                if (c.x < bb[j].x0 || c.x > bb[j].x1 || c.y < bb[j].y0 || c.y > bb[j].y1) continue;
                in = true;
                for (const HP& h : hp[j]) if (h.nx * c.x + h.ny * c.y + h.c < 0) { in = false; break; }
            }
            if (!in) continue;
            P q = c - sg[bi].a; double t = clamp(dot(q, sg[bi].u), 0.0, sg[bi].l);
            P g{(t * sg[bi].u.x - q.x) / bd, (t * sg[bi].u.y - q.y) / bd};  // towards the exit
            double an = atan2(g.y, g.x); if (an < 0) an += 6.283185307179586;
            uint32_t ai = uint32_t(an / 6.283185307179586 * 65536) & 65535;
            uint32_t di = min<uint32_t>(16383, uint32_t(bd * 16));
            o = (1u << 30) | (di << 16) | ai;
        }
    }
    f.pool.shrink_to_fit();
}

// depth of penetration at relative displacement (field frame); optional exit direction
static inline float fieldDepth(const Field& f, float x, float y, float* gx = nullptr, float* gy = nullptr) {
    float fx = (x - f.ox) * HI, fy = (y - f.oy) * HI;
    if (fx < 0 || fy < 0) return 0;
    int ix = (int)fx, iy = (int)fy;
    if (ix >= f.nx || iy >= f.ny) return 0;
    uint32_t c = f.cell[size_t(iy) * f.nx + ix];
    if (!c) return 0;
    if ((c >> 30) == 1) {
        float ca = COS[c & 65535], sa = SIN[c & 65535];
        float dx = x - (f.ox + (ix + 0.5f) * H), dy = y - (f.oy + (iy + 0.5f) * H);
        if (gx) *gx = ca, *gy = sa;
        return max(0.05f, ((c >> 16) & 16383) * 0.0625f - (dx * ca + dy * sa));
    }
    const float* p = &f.pool[c & 0x3fffffff]; int n = (int)*p++;
    float bd = 1e30f, bs = 0, bex = 0, bey = 0, bux = 0, buy = 0;
    for (int k = 0; k < n; k++, p += 5) {
        float qx = x - p[0], qy = y - p[1], t = qx * p[2] + qy * p[3];
        t = t < 0 ? 0 : t > p[4] ? p[4] : t;
        float ex = qx - t * p[2], ey = qy - t * p[3], d = ex * ex + ey * ey, s = p[2] * qy - p[3] * qx;
        // equal distance = shared vertex: the edge seen most frontally gives the right sign.
        // Coordinates carry ~1e-4 mm float noise, i.e. ~2e-4*dist on the squared distance.
        float tol = bd < 1e29f ? 6e-4f * sqrtf(bd) + 1e-6f : 0.f;
        if (d < bd - tol || (d < bd + tol && fabsf(s) > fabsf(bs))) {
            bd = min(d, bd); bs = s; bex = ex; bey = ey; bux = p[2]; buy = p[3];
        }
    }
    float d = sqrtf(bd), dep = (bs >= 0 ? d : -d) + (float)GAP;
    if (dep <= 0) return 0;
    if (gx) {
        if (d > 1e-3f) { float sg = bs >= 0 ? -1.f / d : 1.f / d; *gx = bex * sg; *gy = bey * sg; }
        else { *gx = buy; *gy = -bux; }  // outward normal of a ccw edge
    }
    return dep;
}
// absolute positions are double; only the relative displacement is narrowed to float
static inline float pairDepth(int ta, int ra, double ax, double ay, int tb, int rb, double bx, double by, float* gx = nullptr, float* gy = nullptr) {
    // gradient = direction in which b must move away from a
    float dx = float(bx - ax), dy = float(by - ay); int rel = ra ^ rb; float d, s;
    if (ta <= tb) s = ra ? -1.f : 1.f;
    else { swap(ta, tb); s = rb ? 1.f : -1.f; }
    if (gx) { d = fieldDepth(F[fid(ta, tb, rel)], s * dx, s * dy, gx, gy); *gx *= s; *gy *= s; }
    else d = fieldDepth(F[fid(ta, tb, rel)], s * dx, s * dy);
    return d;
}

// ---------------------------------------------------------------- layout & search
struct Item {
    int type, set, rots = 3;                       // rots: bit 0 = 0 deg allowed, bit 1 = 180 deg allowed
    bool fixed = false; double fx = 0, fy = 0;     // locked by the user: immovable obstacle at centre (fx,fy)
    bool flip() const { return rots == 3 && !fixed; }
};
struct Sol { vector<double> x, y; vector<uint8_t> r; double L = 1e18; double loss = 1e18; };

struct Layout {
    const vector<Item>* items; int n, n8; Rng rng; double L = 0;
    vector<double> x, y, dw, dh;          // positions and half extents, double
    vector<float> fx, fy, hw, hh, D, Wt;  // float copies for the AVX2 broad phase only
    vector<uint8_t> r; vector<int> t; vector<float> q;
    vector<int> mov;  // indices of the pieces that may move
    uint64_t evals = 0; double deadline = 1e18;
    Layout(const vector<Item>& it, uint64_t seed) : items(&it), n((int)it.size()), rng(seed) {
        n8 = (n + 7) & ~7;
        x.assign(n, 0); y.assign(n, 0); dw.resize(n); dh.resize(n); fx.assign(n8, 1e9f); fy.assign(n8, 1e9f); hw.assign(n8, 0); hh.assign(n8, 0); r.assign(n, 0); t.resize(n); q.resize(n);
        double am = 0; for (auto& i : it) am += S[i.type].area; am /= n;
        for (int i = 0; i < n; i++) {
            t[i] = it[i].type; dw[i] = S[t[i]].hw; dh[i] = S[t[i]].hh; hw[i] = (float)dw[i]; hh[i] = (float)dh[i];
            q[i] = (float)pow(S[t[i]].area / am, QP);
            r[i] = it[i].rots == 2; if (it[i].fixed) x[i] = it[i].fx, y[i] = it[i].fy; else mov.push_back(i);
        }
        D.assign(size_t(n) * n8, 0); Wt.assign(size_t(n) * n8, 1);
    }
    const atomic<bool>* halt = nullptr;
    bool stop() const { return now() > deadline || (halt && halt->load(memory_order_relaxed)); }
    // every move goes through here: a piece can never leave [0,L] x [0,W]
    void clampPos(int i, double& px, double& py) const {
        double lo = dw[i] + EDGE, hi = L - dw[i] - EDGE;
        px = hi < lo ? max(dw[i], hi) : px >= lo ? min(px, hi) : lo;  // NaN ends up at lo
        lo = dh[i] + EDGE; hi = W - dh[i] - EDGE;
        py = hi < lo ? W * 0.5 : py >= lo ? min(py, hi) : lo;
    }
    bool fixed(int i) const { return (*items)[i].fixed; }
    bool inside(int i) const {
        if (fixed(i)) return x[i] + dw[i] <= L - EDGE + 1e-9;  // where the user put it is the user's call; checked before it gets here
        double mx = min(CLEAR, max(0.0, L - EDGE - 2 * dw[i])), my = min(CLEAR, max(0.0, W * 0.5 - dh[i]));
        return x[i] - dw[i] >= mx - 1e-9 && x[i] + dw[i] <= L - EDGE + 1e-9 && y[i] - dh[i] >= my - 1e-9 && y[i] + dh[i] <= W - my + 1e-9;
    }
    void sync(int i) { fx[i] = (float)x[i]; fy[i] = (float)y[i]; }
    // weighted overlap of item i at (px,py,rot); stops once above bound
    float eval(int i, double px, double py, int rot, float bound) {
        evals++;
        __m256 X = _mm256_set1_ps((float)px), Y = _mm256_set1_ps((float)py), HW = _mm256_set1_ps(hw[i] + 0.01f), HH = _mm256_set1_ps(hh[i] + 0.01f);
        const __m256 AB = _mm256_castsi256_ps(_mm256_set1_epi32(0x7fffffff));
        float s = 0; const float* w = &Wt[size_t(i) * n8];
        for (int k = 0; k < n8; k += 8) {
            __m256 a = _mm256_and_ps(AB, _mm256_sub_ps(_mm256_loadu_ps(&fx[k]), X));
            __m256 b = _mm256_and_ps(AB, _mm256_sub_ps(_mm256_loadu_ps(&fy[k]), Y));
            int m = _mm256_movemask_ps(_mm256_and_ps(
                _mm256_cmp_ps(a, _mm256_add_ps(HW, _mm256_loadu_ps(&hw[k])), _CMP_LT_OQ),
                _mm256_cmp_ps(b, _mm256_add_ps(HH, _mm256_loadu_ps(&hh[k])), _CMP_LT_OQ)));
            while (m) {
                int j = k + (int)_tzcnt_u32(m); m &= m - 1;
                if (j == i) continue;
                float d = pairDepth(t[i], rot, px, py, t[j], r[j], x[j], y[j]);
                if (d > 0) { s += (d + LC) * w[j] * q[j]; if (s >= bound) return s; }
            }
        }
        return s;
    }
    void refreshRow(int i) {
        float* row = &D[size_t(i) * n8];
        for (int j = 0; j < n; j++) {
            float d = 0;
            if (j != i && !(fixed(i) && fixed(j)) && fabs(x[i] - x[j]) < dw[i] + dw[j] + 0.01 && fabs(y[i] - y[j]) < dh[i] + dh[j] + 0.01)
                d = pairDepth(t[i], r[i], x[i], y[i], t[j], r[j], x[j], y[j]);
            row[j] = d; D[size_t(j) * n8 + i] = d;
        }
    }
    void refreshAll() { for (int i = 0; i < n; i++) sync(i); for (int i = 0; i < n; i++) refreshRow(i); }
    double total() const {
        double s = 0;
        for (int i = 0; i < n; i++) for (int j = i + 1; j < n; j++) { float d = D[size_t(i) * n8 + j]; if (d > 0) s += (d + 0.3) * q[i] * q[j]; }
        return s;
    }
    float rowLoss(int i) const {
        float s = 0; const float *d = &D[size_t(i) * n8];
        for (int j = 0; j < n; j++) s += d[j];
        return s;
    }
    struct Cand { double x, y; float e; int r; };
    void descend(int i, Cand& c, float st, float mn) {
        float sx = st, sy = st;
        while ((sx > mn || sy > mn) && c.e > 0) {
            int ax = rng.i(4); float dx = 0, dy = 0;
            if (ax == 0) dx = sx; else if (ax == 1) dy = sy; else { dx = sx * 0.7071f; dy = (ax == 2 ? 1 : -1) * sy * 0.7071f; }
            double ax1 = c.x + dx, ay1 = c.y + dy, ax2 = c.x - dx, ay2 = c.y - dy;
            clampPos(i, ax1, ay1); clampPos(i, ax2, ay2);
            float e1 = eval(i, ax1, ay1, c.r, c.e), e2 = eval(i, ax2, ay2, c.r, min(c.e, e1));
            bool ok = false;
            if (e2 < e1 && e2 < c.e) c.x = ax2, c.y = ay2, c.e = e2, ok = true;
            else if (e1 < c.e) c.x = ax1, c.y = ay1, c.e = e1, ok = true;
            float m = ok ? 1.1f : 0.5f;
            if (ax == 0) sx *= m; else if (ax == 1) sy *= m; else { m = ok ? 1.1f : 0.7071f; sx *= m; sy *= m; }
        }
    }
    int nCont = NC, nFoc = NF;
    bool moveItem(int i) {
        float cur = eval(i, x[i], y[i], r[i], 1e30f);
        if (cur <= 0) return false;
        const int K = KB; Cand best[16]; int nb = 0; const Shape& s = S[t[i]]; bool flip = (*items)[i].flip();
        auto push = [&](Cand c) {
            for (int k = 0; k < nb; k++) if (best[k].r == c.r && fabs(best[k].x - c.x) + fabs(best[k].y - c.y) < 0.1 * s.minDim) {
                if (c.e < best[k].e) { best[k] = c; for (; k > 0 && best[k].e < best[k - 1].e; k--) swap(best[k], best[k - 1]); }
                return;
            }
            if (nb < K) best[nb++] = c; else if (c.e < best[K - 1].e) best[K - 1] = c; else return;
            for (int k = nb - 1; k > 0 && best[k].e < best[k - 1].e; k--) swap(best[k], best[k - 1]);
        };
        push({x[i], y[i], cur, r[i]});
        auto bnd = [&] { return nb == K ? best[K - 1].e : 1e30f; };
        double lx = dw[i], hx = L - dw[i], ly = dh[i], hy = W - dh[i];
        for (int k = 0; k < nCont; k++) {
            double px = rng.u(lx, max(lx, hx)), py = rng.u(ly, max(ly, hy)); int rr = flip ? int(rng.next() >> 20 & 1) : r[i];
            clampPos(i, px, py); float e = eval(i, px, py, rr, bnd()); if (e < bnd()) push({px, py, e, rr});
        }
        for (int k = 0; k < nFoc; k++) {
            double sc = s.minDim * (k & 1 ? 0.12 : 0.5);
            double px = x[i] + rng.gauss() * sc, py = y[i] + rng.gauss() * sc; int rr = flip && (k & 3) == 3 ? 1 - r[i] : r[i];
            clampPos(i, px, py); float e = eval(i, px, py, rr, bnd()); if (e < bnd()) push({px, py, e, rr});
        }
        for (int k = 0; k < nb; k++) descend(i, best[k], (float)s.minDim * 0.25f, (float)s.minDim * 0.02f);
        Cand b = best[0];  // always a real, in-bounds candidate (the current position is one of them)
        for (int k = 1; k < nb; k++) if (best[k].e < b.e) b = best[k];
        descend(i, b, (float)s.minDim * 0.01f, (float)MNS);
        if (!(b.e < cur)) return false;
        x[i] = b.x; y[i] = b.y; r[i] = (uint8_t)b.r; clampPos(i, x[i], y[i]); sync(i); refreshRow(i);
        return true;
    }
    void updateWeights() {
        float mx = 0; for (float d : D) mx = max(mx, d);
        if (mx <= 0) return;
        float a = (WUP - 1.2f) / mx, top = 0;
        for (size_t k = 0; k < D.size(); k++) {
            float d = D[k], w = Wt[k];
            Wt[k] = d > 0 ? w * (1.2f + a * d) : max(1.f, w * WDN);
            top = max(top, Wt[k]);
        }
        // only weight ratios matter: rescale long before float overflow
        if (top > WCAP) { float f = 1e3f / top; for (float& w : Wt) w = max(1.f, w * f); }
    }
    // Simultaneous separation: push overlapping pairs apart along exact NFP normals (contact solver)
    vector<pair<int, int>> prs;
    bool relax(int sweeps, float maxD) {
        vector<double> x0(x), y0(y);
        for (int s = 0; s < sweeps; s++) {
            if (s % 20 == 0) {
                prs.clear();
                for (int i = 0; i < n; i++) for (int j = i + 1; j < n; j++)
                    if (!(fixed(i) && fixed(j)) && fabs(x[i] - x[j]) < dw[i] + dw[j] + 6 && fabs(y[i] - y[j]) < dh[i] + dh[j] + 6) prs.push_back({i, j});
            }
            float mx = 0;
            for (size_t k = 0; k < prs.size(); k++) {
                auto [i, j] = prs[k]; float gx, gy;
                if (fabs(x[i] - x[j]) >= dw[i] + dw[j] + 0.01 || fabs(y[i] - y[j]) >= dh[i] + dh[j] + 0.01) continue;
                float d = pairDepth(t[i], r[i], x[i], y[i], t[j], r[j], x[j], y[j], &gx, &gy);
                if (d <= 0) continue;
                mx = max(mx, d); double h = (d * 1.25 + 0.0005) * 0.5;
                if (fixed(i) || fixed(j)) {  // an obstacle does not give way: the other piece takes the full correction
                    int k2 = fixed(i) ? j : i; double sg = fixed(i) ? 2 : -2;
                    x[k2] += sg * gx * h; y[k2] += sg * gy * h; clampPos(k2, x[k2], y[k2]); continue;
                }
                x[i] -= gx * h; y[i] -= gy * h; x[j] += gx * h; y[j] += gy * h;
                double a = x[i], b = y[i]; clampPos(i, x[i], y[i]); double ex = a - x[i], ey = b - y[i];
                x[j] -= ex; y[j] -= ey;  // wall reaction goes to the partner
                a = x[j]; b = y[j]; clampPos(j, x[j], y[j]); ex = a - x[j]; ey = b - y[j];
                if (ex != 0 || ey != 0) { x[i] -= ex; y[i] -= ey; clampPos(i, x[i], y[i]); }
            }
            if (mx == 0) { refreshAll(); if (total() == 0) return true; }
            if (mx > maxD * 6) break;
        }
        x = x0; y = y0; return false;
    }
    // Acceptance test, all in double and independent of the NFP fields: fabric bounds + clearance >= CLEAR
    // between every pair of convex parts (separating axis, exact distance when the axis test is not enough).
    bool verify() const {
        for (int i = 0; i < n; i++) if (!inside(i)) { REJ++; return false; }
        auto sep = [](const Poly& p, const Poly& q, P o) {  // max over edges of p of the distance to q+o
            double best = -1e18;
            for (size_t k = 0; k < p.size(); k++) {
                P e = p[(k + 1) % p.size()] - p[k]; double l = len(e), m = 1e18; if (l < 1e-9) continue;
                for (auto& c : q) m = min(m, -cross(e, c + o - p[k]) / l);
                best = max(best, m);
            }
            return best;
        };
        auto dist = [](const Poly& p, const Poly& q, P o) {  // disjoint convex polygons: vertex-edge distance
            double m = 1e18;
            for (size_t a = 0; a < p.size(); a++) for (size_t b = 0; b < q.size(); b++) {
                P a0 = p[a], a1 = p[(a + 1) % p.size()], b0 = q[b] + o, b1 = q[(b + 1) % q.size()] + o;
                m = min(m, min(distSeg(a0, b0, b1), distSeg(b0, a0, a1)));
            }
            return m;
        };
        for (int i = 0; i < n; i++) for (int j = i + 1; j < n; j++) {
            if (fixed(i) && fixed(j)) continue;
            if (fabs(x[i] - x[j]) >= dw[i] + dw[j] + CLEAR || fabs(y[i] - y[j]) >= dh[i] + dh[j] + CLEAR) continue;
            const auto &A = r[i] ? S[t[i]].neg : S[t[i]].parts, &B = r[j] ? S[t[j]].neg : S[t[j]].parts;
            P d{x[j] - x[i], y[j] - y[i]};
            for (auto& p : A) for (auto& q : B) {
                double g = sep(p, q, d); if (g >= CLEAR) continue;
                g = max(g, sep(q, p, P{-d.x, -d.y})); if (g >= CLEAR) continue;
                if (g <= 0 || dist(p, q, d) < CLEAR) { REJ++; return false; }
            }
        }
        return true;
    }
    void save(Sol& s) const { s.x = x; s.y = y; s.r = r; s.L = L; }
    void load(const Sol& s) { x = s.x; y = s.y; r = s.r; L = s.L; refreshAll(); }
    void resetW() { fill(Wt.begin(), Wt.end(), 1.f); }

    bool separate(int maxStrikes, int maxNoImp, Sol& mn) {
        resetW(); refreshAll(); double cur = total(); save(mn); mn.loss = cur;
        if (cur == 0) return true;
        vector<int> ord(n); int strikes = 0;
        while (strikes < maxStrikes) {
            int noimp = 0; double start = mn.loss;
            while (noimp < maxNoImp) {
                ord.clear(); for (int i : mov) if (rowLoss(i) > 0) ord.push_back(i);
                for (size_t k = ord.size(); k > 1; k--) swap(ord[k - 1], ord[rng.i((int)k)]);
                for (int i : ord) { if (stop()) break; if (rowLoss(i) > 0) moveItem(i); }  // big markers: a pass can take seconds
                cur = total();
                if (cur == 0) return true;
                if (stop()) return false;
                float mx = 0; for (float d : D) mx = max(mx, d);
                if (RLX && mx < 4.f && relax(120, mx)) { RELOK++; return true; }
                if (cur < mn.loss) { if (cur < 0.98 * mn.loss) noimp = 0; else noimp++; save(mn); mn.loss = cur; }
                else noimp++;
                updateWeights();
                if (stop()) return false;
            }
            if (mn.loss < 0.98 * start) strikes = 0; else strikes++;
            Sol k = mn; load(k); updateWeights();
        }
        return false;
    }
    void shrinkTo(double nl) {
        double d = L - nl, sp = rng.u(0, L); L = nl;
        for (int i : mov) { if (x[i] > sp) x[i] -= d; clampPos(i, x[i], y[i]); }
    }
    void disrupt() {
        // swap two distinct large pieces and carry along whatever sits inside the vacated area
        vector<int> id(mov); int nm = (int)id.size(); if (nm < 2) return;
        sort(id.begin(), id.end(), [&](int a, int b) { return S[t[a]].area > S[t[b]].area; });
        double tot = 0, c = 0; for (int i : mov) tot += S[t[i]].area;
        int k = 0; while (k < nm && c < 0.7 * tot) c += S[t[id[k++]]].area;
        k = max(k, 2);
        int a = id[rng.i(k)], b = a;
        for (int g = 0; g < 50; g++) { b = id[rng.i(k)]; if (b != a && (t[a] != t[b] || r[a] != r[b])) break; }
        if (a == b) return;
        double dx = x[b] - x[a], dy = y[b] - y[a];
        for (int j : mov) {
            if (j == a || j == b || S[t[j]].area > 0.5 * min(S[t[a]].area, S[t[b]].area)) continue;
            bool ia = fabs(x[j] - x[a]) < hw[a] * 0.9f && fabs(y[j] - y[a]) < hh[a] * 0.9f, ib = fabs(x[j] - x[b]) < hw[b] * 0.9f && fabs(y[j] - y[b]) < hh[b] * 0.9f;
            if (ia && !ib) x[j] += dx, y[j] += dy; else if (ib && !ia) x[j] -= dx, y[j] -= dy;
            clampPos(j, x[j], y[j]);
        }
        swap(x[a], x[b]); swap(y[a], y[b]); clampPos(a, x[a], y[a]); clampPos(b, x[b], y[b]);
    }
    ~Layout() { EV += evals; }
    double extent() const { double m = 0; for (int i = 0; i < n; i++) m = max(m, x[i] + dw[i]); return m + EDGE; }  // real marker length = L - EDGE
};

struct Marker {
    int id; double weight, budget; vector<Item> items; double area = 0, minL = 0;
    mutex mu; Sol best; int G = 0; vector<Sol> grp;  // best layout of every cooperating thread group
    bool firstOnly = false; atomic<bool> found{false};  // feasibility probe: stop at the first layout
    void offer(const Sol& s) { lock_guard<mutex> g(mu); if (s.L < best.L) best = s; found = true; }
};

static void explore(Marker& M, int g, uint64_t seed, double deadline, Sol& out) {
    auto publish = [&](const Sol& s) { M.offer(s); lock_guard<mutex> k(M.mu); if (s.L < M.grp[g].L) M.grp[g] = s; };
    Layout l(M.items, seed); l.deadline = deadline; if (M.firstOnly) l.halt = &M.found;
    for (int i : l.mov) if (M.items[i].flip()) l.r[i] = uint8_t(l.rng.next() >> 20 & 1);
    double dens = 0.80; Sol inf; bool resume;
    { lock_guard<mutex> k(M.mu); resume = M.grp[g].L < 1e17; if (resume) out = M.grp[g]; }
    if (resume) l.load(out);
    if (!resume && M.minL > LMAX) return;
    auto scatter = [&] { for (int i : l.mov) { l.x[i] = l.rng.u(0, l.L); l.y[i] = l.rng.u(0, W); l.clampPos(i, l.x[i], l.y[i]); } };
    for (int fails = 0; !resume; fails++) {  // initial feasible layout
        l.L = min(LMAX, max(M.minL, M.area / W / dens));
        bool capped = l.L >= LMAX;           // tight table: work directly at the table length
        if (capped && fails % 4) { l.load(inf); l.disrupt(); } else scatter();
        if (l.separate(M.firstOnly && !capped ? 1 : 3, M.firstOnly && !capped ? 25 : 60, inf) && l.verify()) break;
        if (!capped) dens *= M.firstOnly ? 0.9 : 0.95;  // probes only ask whether a layout comes quickly
        if (l.stop()) {
            if (M.best.L < 1e17 || capped || LMAX < 1e17 || dens < 0.05) return;
            if (M.firstOnly) return;         // a probe: too slow is an answer too
            dens *= 0.75; l.deadline = now() + 0.5;  // out of time without any layout: take a loose one, one always exists
        }
    }
    l.deadline = deadline;
    if (!resume) { l.L = l.extent(); l.save(out); publish(out); }
    double step = resume ? STEP : 0.01; vector<Sol> pool;
    while (!l.stop()) {
        double nl = max(M.minL, out.L * (1 - step));
        if (nl >= out.L - 1e-3) break;
        l.shrinkTo(nl); pool.clear();
        while (!l.stop()) {
            if (l.separate(STR, step > 0.004 ? 60 : NOIMP, inf) && l.verify()) { l.L = l.extent(); l.save(out); publish(out); break; }
            if (l.stop()) break;
            if (step > STEP * 2.1) { step *= 0.5; l.load(out); l.shrinkTo(out.L * (1 - step)); continue; }
            { lock_guard<mutex> k(M.mu); if (M.grp[g].L < out.L * (1 - ADOPT)) { out = M.grp[g]; l.load(out); break; } }
            pool.push_back(inf); sort(pool.begin(), pool.end(), [](const Sol& a, const Sol& b) { return a.loss < b.loss; });
            if (pool.size() > 12) pool.pop_back();
            double g = min(0.999, fabs(l.rng.gauss()) * 0.25);
            l.load(pool[int(g * pool.size())]); for (int k = 0; k < (int)DIS; k++) l.disrupt();
        }
    }
}
static void compress(Marker& M, uint64_t seed, double t0, double deadline, Sol s, bool share) {
    Layout l(M.items, seed); l.deadline = deadline; Sol inf; int fails = 0;
    l.load(s);
    while (!l.stop()) {
        double f = (now() - t0) / max(1e-9, deadline - t0), step = 0.0008 * pow(0.02, f);
        if (share) { lock_guard<mutex> g(M.mu); if (M.best.L < s.L * (1 - 0.0004)) s = M.best, fails = 0; }
        l.load(s); double nl = max(M.minL, s.L * (1 - step));
        if (nl >= s.L - 1e-4) break;
        l.shrinkTo(nl); l.refreshAll();
        float mx = 0; for (float d : l.D) mx = max(mx, d);
        bool ok = l.relax(400, max(mx, 1.f)) && l.verify();
        if (!ok) { l.load(s); l.shrinkTo(nl); if (fails > 6 && l.rng.i(3) == 0) l.disrupt(); ok = l.separate(3, 60, inf) && l.verify(); }
        if (ok) { l.L = l.extent(); if (l.L < s.L) { l.save(s); M.offer(s); } fails = 0; } else fails++;
    }
}

template <class Fn> static void par(int th, Fn fn) {
    vector<thread> v; for (int i = 0; i < th; i++) v.emplace_back([=] { fn(i); });
    for (auto& t : v) t.join();
}

// Server on stdin/stdout. Prints READY once the NFP tables exist. Header: W mode threads seed exploreFrac simplify tableLength(0=none) nTypes, shapes. Commands:
//   MARK id k (type set rots fixed [r tx ty])*k | INIT id (r tx ty)*k -> "id L|-1" (existing layout as starting point)
//   FEAS sec n id* -> "id L|-1 seconds" per marker | NEST sec n id* -> "id L|-1" per marker | RACE sec np (k (id plies)*)* -> OK
//   GET id -> "n L" + n lines "type set rot tx ty" | QUIT
int main() {
    istream& in = cin; string mode; int threads; uint64_t seed; double exploreFrac, simp, table;
    in >> W >> mode >> threads >> seed >> exploreFrac >> simp >> table >> NT;
    if (table > 0) LMAX = table + EDGE;
    for (int i = 0; i < 65536; i++) COS[i] = (float)cos((i + .5) * 6.283185307179586 / 65536), SIN[i] = (float)sin((i + .5) * 6.283185307179586 / 65536);
    S.resize(NT);
    for (auto& s : S) {
        int n; in >> n; Poly v(n); double x0 = 1e18, y0 = 1e18, x1 = -1e18, y1 = -1e18;
        for (auto& p : v) { in >> p.x >> p.y; x0 = min(x0, p.x); x1 = max(x1, p.x); y0 = min(y0, p.y); y1 = max(y1, p.y); }
        s.cx = (x0 + x1) / 2; s.cy = (y0 + y1) / 2;
        for (auto& p : v) p.x -= s.cx, p.y -= s.cy;
        s.area = fabs(sarea(v)); if (sarea(v) < 0) reverse(v.begin(), v.end());
        s.v = simplifyOut(v, simp); s.hw = 0; s.hh = 0;
        for (auto& p : s.v) s.hw = max(s.hw, fabs(p.x)), s.hh = max(s.hh, fabs(p.y));
        s.minDim = 2 * min(s.hw, s.hh); s.parts = convexParts(s.v);
        double a = 0; for (auto& p : s.parts) a += sarea(p);
        if (fabs(a - sarea(s.v)) > 1e-3 * s.area) fprintf(stderr, "WARN decomposition area mismatch %f vs %f\n", a, sarea(s.v));
        for (auto p : s.parts) { for (auto& c : p) c.x = -c.x, c.y = -c.y; s.neg.push_back(p); }
    }
    F.resize(size_t(NT) * (NT + 1)); vector<array<int, 3>> jobs;
    // tables are built on first use: a marker only needs the pairs of its own piece types
    vector<char> built(NT * (NT + 1), 0);
    auto need = [&](const vector<Item>& items) {
        vector<char> has(NT, 0); for (auto& i : items) has[i.type] = 1;
        jobs.clear();
        for (int b = 0; b < NT; b++) if (has[b]) for (int a = 0; a <= b; a++) if (has[a])
            for (int r = 0; r < 2; r++) if ((r == 0 || mode != "all_one_way") && !built[fid(a, b, r)]) { built[fid(a, b, r)] = 1; jobs.push_back({a, b, r}); }
        atomic<int> nj{0};
        par(threads, [&](int) { for (int j; (j = nj++) < (int)jobs.size();) buildField(S[jobs[j][0]], S[jobs[j][1]], jobs[j][2], F[fid(jobs[j][0], jobs[j][1], jobs[j][2])]); });
    };
    size_t mem = 0; for (auto& f : F) mem += f.cell.size() * 4 + f.pool.size() * 4;
    size_t vs = 0, ps = 0; for (auto& s : S) vs += s.v.size(), ps += s.parts.size();
    fprintf(stderr, "nfp %.2fs, %zu fields, %.0f MB, avg verts %.1f parts %.1f\n", now(), jobs.size(), mem / 1e6, double(vs) / NT, double(ps) / NT);

    printf("READY\n"); fflush(stdout);
    map<int, Marker> ms;
    struct Plan { vector<pair<int, int>> mk; double fabric = 0; }; vector<Plan> plans;
    auto run = [&](Marker& M, double sec, bool final) {
        double t0 = now(), tE = t0 + sec * (final ? exploreFrac : 1);
        // small markers converge fast but to different local optima -> independent thread groups
        int Gmax = max(1, threads / 4);
        if (!M.G) { M.G = M.items.size() <= 70 ? Gmax : 1; M.grp.assign(Gmax, Sol()); if (M.best.L < 1e17) M.grp[0] = M.best; }
        int chunks = final ? max(1, min(5, int((tE - t0) / 6))) : 1;
        for (int c = 0; c < chunks && now() < tE; c++) {
            double cE = c == chunks - 1 ? tE : now() + (tE - now()) / (chunks - c); vector<Sol> res(threads), before = M.grp;
            par(threads, [&](int i) { explore(M, i % M.G, seed * 1000003 + M.id * 1009 + i + int(now() * 1000) * 7ull, cE, res[i]); });
            if (!final || c >= chunks - 1) continue;
            if (M.G == 1) { if (M.grp[0].L > before[0].L * (1 - 2e-4)) M.G = Gmax; }
            else for (int g = 0; g < M.G; g++) if (before[g].L < 1e17 && M.grp[g].L > before[g].L * (1 - 2e-4)) M.grp[g] = Sol();  // stale: restart, M.best is kept
        }
        if (final) {
            double t1 = now(), tC = t0 + sec;
            if (tC > t1 && M.best.L < 1e17) par(threads, [&](int i) { compress(M, seed * 104729 + M.id * 37 + i, t1, tC, M.best, true); });
        }
        fprintf(stderr, "  marker %d n=%zu +%.1fs -> %.3f%%\n", M.id, M.items.size(), now() - t0, M.area / W / M.best.L * 100);
    };
    vector<int> alive;
    // markers with more pieces are further from convergence after a short run -> expected gain bonus
    auto score = [&](const Plan& p) { double f = 0, ar = 0; for (auto [m, c] : p.mk) ar += ms[m].area * c; for (auto [m, c] : p.mk) f += 1 / ar * ms[m].best.L * c * (1 - 1e-4 * min<double>(160, (double)ms[m].items.size())); return f; };
    auto round = [&](double sec, bool final) {
        // seconds per marker ~ fabric it carries; a marker shared by plans is improved once
        map<int, double> need;
        for (int i : alive) {
            double tot = 0, sq = 0; for (auto [m, c] : plans[i].mk) tot += ms[m].area * c, sq += sqrt(ms[m].area * c);
            for (auto [m, c] : plans[i].mk) need[m] = max(need[m], (0.8 * ms[m].area * c / tot + 0.2 * sqrt(ms[m].area * c) / sq));
        }
        double sum = 0; for (auto& kv : need) sum += kv.second;
        for (auto& kv : need) run(ms[kv.first], sec * kv.second / sum, final);
        for (auto& p : plans) { p.fabric = 0; for (auto [m, c] : p.mk) p.fabric += ms[m].best.L * c; }
        sort(alive.begin(), alive.end(), [&](int a, int b) { return score(plans[a]) < score(plans[b]); });
        for (int i : alive) fprintf(stderr, " plan %d: %.3f m\n", i, plans[i].fabric / 1000);
    };
    // Race of cutting plans (successive halving): all plans get a short nesting budget, the better
    // ones survive each round, the winner gets the rest. Markers resume from their best layout.
    auto race = [&](double total) {
        int np = (int)plans.size(); double start = now(); alive.resize(np); iota(alive.begin(), alive.end(), 0);
        double shares[3] = {0.24, 0.20, 0.56};
        if (np <= 2) shares[0] = 0, shares[1] = np == 2 ? 0.3 : 0, shares[2] = np == 2 ? 0.7 : 1;
        for (int k = 0; k < 3; k++) {
            if (shares[k] <= 0) continue;
            fprintf(stderr, "round %d (%zu plans)\n", k + 1, alive.size());
            round(k == 2 ? max(0.05, total - (now() - start)) : total * shares[k], k == 2);
            if (k == 0) alive.resize(max<size_t>(2, min<size_t>(3, alive.size())));
            if (k == 1) alive.resize(1);
        }
    };
    for (string cmd; in >> cmd && cmd != "QUIT";) {
        if (cmd == "MARK") {
            int id, k; in >> id >> k; Marker& M = ms[id]; M.id = id; M.items.resize(k); double wide = 0, lock = 0;
            for (auto& i : M.items) {
                int fx; in >> i.type >> i.set >> i.rots >> fx; const Shape& s = S[i.type];
                if (fx) {
                    int r; double tx, ty; in >> r >> tx >> ty; i.fixed = true; i.rots = r ? 2 : 1;
                    i.fx = r ? tx - s.cx : tx + s.cx; i.fy = r ? ty - s.cy : ty + s.cy; lock = max(lock, i.fx + s.hw + EDGE);
                }
                M.area += S[i.type].area; wide = max(wide, 2 * S[i.type].hw);
                if (2 * S[i.type].hh > W + 1e-6) wide = 1e17;
            }
            M.minL = max(M.area / W, wide + 0.01);
            if (wide + EDGE <= LMAX) M.minL = min(M.minL, max(M.area / W, LMAX));  // a piece as long as the table still fits
            M.minL = max(M.minL, lock);
            need(M.items);
        } else if (cmd == "INIT") {
            int id; in >> id; Marker& M = ms[id]; Layout l(M.items, seed); Sol s0;
            for (int i = 0; i < l.n; i++) {
                int r; double tx, ty; in >> r >> tx >> ty; const Shape& s = S[M.items[i].type];
                if (!M.items[i].fixed) l.r[i] = (uint8_t)r, l.x[i] = r ? tx - s.cx : tx + s.cx, l.y[i] = r ? ty - s.cy : ty + s.cy;
            }
            l.L = l.extent(); l.refreshAll();
            if (l.L <= LMAX && l.verify()) { l.save(s0); M.offer(s0); }
            else { Sol inf; l.L += 2; l.deadline = now() + 3; for (int i : l.mov) l.clampPos(i, l.x[i], l.y[i]); if (l.separate(3, 60, inf) && l.verify()) { l.L = l.extent(); l.save(s0); M.offer(s0); } }
            printf("%d %.6f\n", id, M.best.L < 1e17 ? M.best.L - EDGE : -1.0);
        } else if (cmd == "NEST") {  // equal time per marker, no compression
            double sec; int k; in >> sec >> k; vector<int> ids(k); for (int& i : ids) in >> i;
            for (int i : ids) run(ms[i], sec / k, false);
            for (int i : ids) printf("%d %.6f\n", i, ms[i].best.L < 1e17 ? ms[i].best.L - EDGE : -1.0);
        } else if (cmd == "FEAS") {
            double sec; int k; in >> sec >> k; vector<int> ids(k); for (int& i : ids) in >> i;
            double end = now() + sec;
            vector<double> used(k, 0);
            for (int pass = 0; pass < 2; pass++) {  // second pass: what the easy ones left over goes to the failures
                vector<int> open; for (int q = 0; q < k; q++) if (ms[ids[q]].best.L >= 1e17 && ms[ids[q]].minL <= LMAX) open.push_back(q);
                for (size_t o = 0; o < open.size() && (pass == 0 || now() < end); o++) {
                    Marker& M = ms[ids[open[o]]]; double t0 = now();
                    M.grp.assign(1, Sol()); M.firstOnly = true; M.found = false;
                    double dl = t0 + max(0.05, end - t0) / double(open.size() - o); vector<Sol> res(threads);
                    par(threads, [&](int i) { explore(M, 0, seed * 7717 + M.id * 1013 + i + int(now() * 1000) * 7ull, dl, res[i]); });
                    M.firstOnly = false; M.G = 0;  // RACE sets up its own thread groups
                    used[open[o]] += now() - t0;
                }
            }
            for (int q = 0; q < k; q++) printf("%d %.6f %.4f\n", ids[q], ms[ids[q]].best.L < 1e17 ? ms[ids[q]].best.L - EDGE : -1.0, used[q]);
        } else if (cmd == "RACE") {
            double sec; int np; in >> sec >> np; plans.assign(np, Plan());
            for (auto& p : plans) { int k; in >> k; p.mk.resize(k); for (auto& [m, c] : p.mk) in >> m >> c; }
            race(sec); fprintf(stderr, "layouts rejected by exact check: %llu\n", (unsigned long long)REJ.load());
            printf("OK\n");
        } else if (cmd == "GET") {
            int id; in >> id; Marker& M = ms[id]; bool ok = M.best.L < 1e17;
            printf("%d %.6f\n", ok ? (int)M.items.size() : 0, ok ? M.best.L - EDGE : -1.0);
            if (ok) for (size_t i = 0; i < M.items.size(); i++) {  // tx,ty for Q = T + Rot*P on ORIGINAL vertices
                const Shape& s = S[M.items[i].type]; int r = M.best.r[i];
                printf("%d %d %d %.9f %.9f\n", M.items[i].type, M.items[i].set, r, r ? M.best.x[i] + s.cx : M.best.x[i] - s.cx, r ? M.best.y[i] + s.cy : M.best.y[i] - s.cy);
            }
        }
        fflush(stdout);
    }
    return 0;
}
