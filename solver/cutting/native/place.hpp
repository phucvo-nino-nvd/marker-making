#pragma once
#include "profile.hpp"
#include <chrono>
#include <numeric>
#include <random>

namespace iu {
using Clock = std::chrono::steady_clock;
using Layout = vector<struct Placed>;

struct Placed {
    V p, half;
    int id;   // 2*source shape plus its half-turn bit
    double start() const { return p.x-half.x; }
    double end() const { return p.x+half.x; }
};

struct Spec {
    int shape;  // base shape * 2
    int turn;   // -1, 0, 1
    bool locked;
    int group;  // -1 if free or fixed per item
};

struct Tables : Catalogue {
    vector<Band> lut[2];
    explicit Tables(double w) : Catalogue(w) {}
    Band get(int i, int j, bool vertical=false) {
        const size_t n = shapes[0].size();
        if (n > 512) return band(i,j,vertical);
        auto& grid = lut[vertical];
        if (grid.empty()) grid.resize(n*n);
        Band &b = grid[n*i+j];
        if (!b.right) {
            b = band(i,j,vertical);
            grid[n*j+i] = grid[n*(i^1)+(j^1)] = {b.left,b.right};
            grid[n*(j^1)+(i^1)] = b;
        }
        return b;
    }
};

struct Search {
    Tables& table;
    double W;
    int n;
    vector<Spec> spec;
    Layout input;
    std::mt19937_64 rng;
    Clock::time_point deadline;
    bool warm = false;
    uint64_t probes=0, pairs=0, evals=0;
    Search(Tables& t, int count, const int* data, const double* poses, uint64_t seed, double budget)
        : table(t), W(t.W), n(count), rng(seed), deadline(Clock::now()+
            std::chrono::duration_cast<Clock::duration>(std::chrono::duration<double>(budget))) {
        warm = poses != nullptr;
        spec.reserve(n);
        input.reserve(n);
        for (int i=0; i<n; ++i) {
            int shape = 2*data[4*i], angle = data[4*i+1], locked = data[4*i+2], group = data[4*i+3];
            if (shape<0 || angle < -1 || angle>1 || group>=n || group < -1 || (locked && !warm))
                throw std::invalid_argument("item");
            spec.push_back({shape,angle,bool(locked),group});
            V half = table.shapes[0].at(shape).half;
            V box = {};
            int turn = angle;
            if (warm) {
                box = {poses[3*i],poses[3*i+1]};
                if (!std::isfinite(box.x) || !std::isfinite(box.y)) throw std::invalid_argument("pose");
                if (turn<0) turn = poses[3*i+2]==180.;
            }
            if (2*half.y>W+EPS) throw std::invalid_argument("height");
            input.push_back({box+half,half,shape+std::max(turn,0)});
        }
    }
    double random() {
        return std::generate_canonical<double,52>(rng);
    }
    int pick(int k) { return int(rng()%static_cast<unsigned>(k)); }
    bool expired() const { return Clock::now() >= deadline; }
    static double length(const Layout& a) {
        double L=0;
        for (const auto& p:a) L=std::max(L,p.end());
        return L;
    }
    bool feasible(const Layout& a, double tol=EPS) {
        vector<int> group(n,-1);
        for (int i=0; i<n; ++i) {
            const auto& s=spec[i];
            const auto& b=a[i];
            if (!std::isfinite(b.p.x) || !std::isfinite(b.p.y)
                || b.start() < -tol || b.p.y-b.half.y < -tol || b.p.y+b.half.y > W+tol)
                return false;
            if (s.locked && (b.p-input[i].p).norm2()>tol*tol) return false;
            if (s.turn>=0 && (b.id&1)!=s.turn) return false;
            if (s.group>=0) {
                int& t=group[s.group];
                if (t>=0 && t!=(b.id&1)) return false;
                t=b.id&1;
            }
            for (int j=0; j<i; ++j) {
                const auto& p=a[j];
                V d=b.p-p.p;
                if (std::abs(d.x) >= p.half.x+b.half.x-tol ||
                    std::abs(d.y) >= p.half.y+b.half.y-tol) continue;
                Band f=table.get(p.id,b.id);
                if (d.x < f.hi(d.y)-tol && d.x > f.lo(d.y)+tol) return false;
            }
        }
        return true;
    }
};

struct Obstacle {
    double x, y, first, last, hh;
    Band band;
};

struct Insertion {
    Search& search;
    vector<Obstacle> obs;
    vector<std::pair<double,double>> pending;
    vector<double> events;
#if defined(IU_C_SCAN) || defined(IU_C_CPU)
    // Every probe in a placement uses the same obstacles. Retain only those
    // whose vertical exclusion interval can meet the chosen strip. This is
    // a stable filter, not a reorder: free_x relies on the left-edge order.
    static constexpr int strips=8;
    std::array<double,strips-1> cuts;
    std::array<vector<Obstacle>,strips> rows;
    void partition() {
        if (obs.size()<24) return;
        for (int k=1;k<strips;++k) cuts[k-1]=search.W*(double(k)/strips);
        for (auto& row:rows) row.clear();
        for (const Obstacle& o:obs) {
            const double r=o.hh-EPS;
            int k=0;
            // Evaluate the original subtraction at each cut. Rearranging it
            // to y < o.y+r can round differently at exact tangencies.
            while (k<strips-1 && cuts[k]-o.y<=-r) ++k;
            for (;;) {
                rows[k].push_back(o);
                if (k==strips-1 || cuts[k]-o.y>=r) break;
                ++k;
            }
        }
    }
    const vector<Obstacle>& scanline(double y) const {
        if (obs.size()<24) return obs;
        return rows[std::upper_bound(cuts.begin(),cuts.end(),y)-cuts.begin()];
    }
#endif
    explicit Insertion(Search& s):search(s) {
        obs.reserve(s.n); pending.reserve(s.n); events.reserve(2*s.n);
    }

    // Keep obstacles sorted by the left edge of the *box*. The left boundary
    // of each forbidden interval can only move right of this value. A new
    // contact may march into an earlier non-blocking interval, so revisit it.
    double free_x(double x, double y, double cutoff) {
#if defined(IU_C_SCAN) || defined(IU_C_CPU)
        // AdaptiveRepair constructs obs itself and does not call prepare.
        return free_in(obs,x,y,cutoff);
    }
    double free_in(const vector<Obstacle>& obstacles,double x,double y,double cutoff) {
#endif
        ++search.probes;
        pending.clear();
#if defined(IU_C_SCAN) || defined(IU_C_CPU)
        for (const Obstacle& o:obstacles) {
#else
        for (const Obstacle& o:obs) {
#endif
            if (o.first >= x-EPS) break;
            double d=y-o.y;
            if (o.last<=x+EPS || std::abs(d)>=o.hh-EPS) continue;
            ++search.pairs;
            double hi=o.x+o.band.hi(d);
            if (hi<=x+EPS) continue;
            double lo=o.x+o.band.lo(d);
            if (lo>=x-EPS) {
                pending.emplace_back(lo,hi);
                continue;
            }
            x=hi;
            for (size_t k=0; k<pending.size();) {
                auto [l,r]=pending[k];
                if (l>=x-EPS) {++k; continue;}
                pending[k]=pending.back();
                pending.pop_back();
                if (r>x+EPS) {x=r; k=0;}
            }
            if (x>=cutoff) break;
        }
        return x;
    }

    void prepare(const Layout& a, const vector<int>& ids, V h, int shape, bool vertical=false) {
        obs.clear();
        for (int j:ids) {
            auto& q=a[j];
            V p=vertical?q.p.swapped():q.p;
            V v=vertical?q.half.swapped():q.half;
            obs.push_back({p.x,p.y,p.x-v.x-h.x,p.x+v.x+h.x,v.y+h.y,
                           search.table.get(q.id,shape,vertical)});
        }
#if defined(IU_C_SCAN) || defined(IU_C_CPU)
        partition();
#endif
    }

    // Minimize the horizontal footprint and optionally bias towards a fabric
    // edge. Probe exact box contacts as well as a grid, then refine locally.
    Placed place(const Layout& a, const vector<int>& ids, const Placed& b, bool free_turn,
                 int levels, double weight, bool top) {
        double W=search.W;
        V h=b.half;
        Placed best=b;
        double cost=INF;
        double step=std::max(0., W-2*h.y)/levels;
        events.clear();
        for (int j:ids) {
            double l=a[j].p.y-a[j].half.y-h.y;
            double r=a[j].p.y+a[j].half.y+h.y;
            if (l>=h.y) events.push_back(l);
            if (r<=W-h.y) events.push_back(r);
        }
        for (int t=0; t<=(free_turn?1:0); ++t) {
            int shape=b.id^t;
            prepare(a,ids,h,shape);
            auto probe=[&](double y) {
                double penalty = weight*(top? W-h.y-y : y-h.y);
                if (cost<=h.x+penalty+EPS) return;
#if defined(IU_C_SCAN) || defined(IU_C_CPU)
                double x=free_in(scanline(y),h.x,y,cost-penalty);
#else
                double x=free_x(h.x,y,cost-penalty);
#endif
                if (x+penalty<cost-EPS) {
                    cost=x+penalty;
                    best={{x,y},h,shape};
                }
            };
            for (int i=0; i<=levels; ++i)
                probe(top? W-h.y-step*i : h.y+step*i);
            for (double y:events) probe(y);
            if (best.id == shape && std::isfinite(cost)) {
                for (double stride=step*0.5; stride>0.02; stride*=0.5) {
                    double y=best.p.y;
                    probe(std::max(h.y,y-stride));
                    probe(std::min(W-h.y,y+stride));
                }
            }
        }
        return best;
    }

    // Remaining (possibly locked) pieces and any preserved fragments are the
    // first obstacles. A common group bit enforces orientation per set.
    void fill(Layout& a, const vector<int>& todo, int style, int levels) {
        vector<char> missing(a.size());
        for (int i:todo) missing[i]=1;
        vector<int> ids;
        vector<int> direction(a.size(),-1);
        auto less=[&](int i,int j){return a[i].start()<a[j].start();};
        for (int i=0;i<search.n;++i) {
            const auto& s=search.spec[i];
            if (!missing[i]) ids.push_back(i);
            if (s.group>=0 && (!missing[i] || s.turn>=0))
                direction[s.group]=a[i].id&1;
        }
        std::sort(ids.begin(),ids.end(),less);
        double weight = style<=0 ? 0. : (style==1?0.015:search.random()*0.16);
        bool top=style>=2 && search.pick(2);
        for (int i:todo) {
            const auto& s=search.spec[i];
            int angle=s.turn;
            if (angle<0 && s.group>=0) {
                int& d=direction[s.group];
                if (d<0) d=style<=1 ? ((s.group+style)%2) : search.pick(2);
                angle=d;
            }
            if (angle>=0) a[i].id=s.shape+angle;
            else if (style>=2) a[i].id=s.shape+search.pick(2);
            a[i]=place(a,ids,a[i],angle<0,levels,weight,top);
            ids.insert(std::lower_bound(ids.begin(),ids.end(),i,less),i);
        }
    }

    Layout construct(int style, int levels) {
        Layout a=search.input;
        vector<int> todo;
        vector<double> key(a.size());
        double power=style>3 ? search.random()*.7:0.;
        for (int i=0; i<search.n; ++i) if (!search.spec[i].locked) {
            todo.push_back(i);
            const auto& shape=search.table.shapes[0][a[i].id];
            V h=a[i].half;
            switch (style) {
                case 0:key[i]=shape.area;break;
                case 1:key[i]=h.x*h.y;break;
                case 2:key[i]=h.x*std::sqrt(h.y);break;
                case 3:key[i]=std::max(h.x,h.y)*std::sqrt(shape.area);break;
                default:key[i]=(shape.area+4*power*h.x*h.y)*(1+(search.random()*2-1)*power);break;
            }
        }
        std::stable_sort(todo.begin(),todo.end(),[&](int i,int j){return key[i]>key[j];});
        fill(a,todo,style,levels);
        return a;
    }
};

} // namespace iu
