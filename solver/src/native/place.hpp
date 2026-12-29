#pragma once
#include "profile.hpp"
#ifdef IU_B911
#include "suffix_schedule.hpp"
#endif /* IU_B911 */
#include <chrono>
#include <numeric>
#include <random>
#ifdef IU_B911
#include <cstring>
#endif /* IU_B911 */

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
#ifdef IU_B911
    Followups follow;
#endif /* IU_B911 */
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

#ifdef IU_B911
// A fill pass only adds stationary obstacles. The first x reachable on
// the exact same y for an oriented shape is monotone in the obstacle set.
// Even an aborted scan returns a lower bound. A complete cached position
// only needs a new scan if some new obstacle intersects its box.
struct ScanCache {
    struct Entry {
        double y=0.,x=0.;
        int phase=-1;
        bool complete=false;
    };
    vector<vector<Entry>> data;
    const vector<int>& todo;
    unsigned cells=256;
    int phase=0;
    explicit ScanCache(Search& s,const vector<int>& sequence):todo(sequence) {
        if(s.n<48 || s.n>1024 || todo.size()<4 || s.table.shapes[0].size()>512)return;
        data.resize(s.table.shapes[0].size());
        while(cells<4u*unsigned(s.n))cells*=2;
    }
    template<class Scan>
    double query(const Layout& a,int shape,V h,double y,double cutoff,Scan&& run) {
        if(data.empty())return run(h.x);
        auto& table=data[shape];
        if(table.empty())table.resize(cells);
        uint64_t b;
        static_assert(sizeof(b)==sizeof(y));
        std::memcpy(&b,&y,sizeof(b));
        uint64_t z=(b^(b>>29))*uint64_t(0x9E3779B97F4A7C15ULL);
        unsigned ix=(z>>32)&(cells-1);
        Entry *best=&table[ix];
        for(unsigned v=0;v<4;++v) {
            auto& e=table[(ix+v)&(cells-1)];
            if(e.phase<0 || e.y==y){best=&e;break;}
            if(e.phase<best->phase)best=&e;
        }
        Entry& slot=*best;
        double start=h.x;
        if(slot.phase>=0 && slot.y==y){
            if(slot.x>=cutoff)return slot.x;
            start=slot.x;
            if(slot.complete){
                int j=slot.phase;
                for(;j<phase;++j){
                    const auto& q=a[todo[j]];
                    if(q.start()-h.x<slot.x-EPS && q.end()+h.x>slot.x+EPS
                       && std::abs(y-q.p.y)<q.half.y+h.y-EPS)break;
                }
                if(j==phase){slot.phase=phase;return slot.x;}
            }
        }
        double x=run(start);
        slot={y,x,phase,x<cutoff};
        return x;
    }
};

// A bitset per band filters the list without changing its order. Retain
// both neighboring bins and perform the ordinary exact y test afterwards.
struct RowMask {
    static constexpr int bins=32;
    vector<uint64_t> bits;
    int stride=0;
    double scale=0.;
    int row(double y) const {
        return int(std::clamp(y*scale,0.,double(bins-1)));
    }
    void index(const vector<Obstacle>& obs,double width) {
        scale=bins/width;
        stride=int((obs.size()+63)/64);
        bits.assign(size_t(bins)*stride,0);
        for (int i=0;i<int(obs.size());++i) {
            const auto& o=obs[i];
            int l=std::max(0,row(o.y-o.hh)-1),r=std::min(bins-1,row(o.y+o.hh)+1);
            uint64_t mark=uint64_t(1)<<(i&63);
            for (int j=l;j<=r;++j) bits[j*stride+i/64]|=mark;
        }
    }
};

#endif /* IU_B911 */
struct Insertion {
#ifdef IU_B911
    RowMask mask;
    double tight=0.;
    // upper bound on the unused length to the next obstacle on this line
    double space(double x, double y, V h) const {
        double slack=std::min(2*h.x,.85*(h.x+h.y));
        const int first=mask.row(y)*mask.stride;
        for (int j=0;j<mask.stride;++j) {
            if(block_max[j]<=x+EPS)continue;
            for (uint64_t bits=mask.bits[first+j];bits;bits&=bits-1) {
                const auto& o=obs[64*j+__builtin_ctzll(bits)];
                if (o.first>=x+slack) return slack;
                double d=y-o.y;
                if(o.last<=x+EPS || std::abs(d)>=o.hh-EPS)continue;
                double lo=o.x+o.band.lo(d)-x;
                if(lo>=-EPS)slack=std::min(slack,std::max(0.,lo));
            }
        }
        return slack;
    }
    vector<double> block_max;
#endif /* IU_B911 */
    Search& search;
    vector<Obstacle> obs;
    vector<std::pair<double,double>> pending;
    vector<double> events;
    explicit Insertion(Search& s):search(s) {
        obs.reserve(s.n); pending.reserve(s.n); events.reserve(2*s.n);
    }

    // Keep obstacles sorted by the left edge of the *box*. The left boundary
    // of each forbidden interval can only move right of this value. A new
    // contact may march into an earlier non-blocking interval, so revisit it.
    double free_x(double x, double y, double cutoff) {
        ++search.probes;
        pending.clear();
#ifndef IU_B911
        for (const Obstacle& o:obs) {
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
#else /* IU_B911 */
        int first=mask.row(y)*mask.stride;
        for (int j=0;j<mask.stride;++j) {
            if(block_max[j]<=x+EPS)continue;
            for (uint64_t bits=mask.bits[first+j];bits;bits&=bits-1) {
                const auto& o=obs[64*j+__builtin_ctzll(bits)];
                if (o.first >= x-EPS) return x;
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
                if (x>=cutoff) return x;
#endif /* IU_B911 */
            }
#ifndef IU_B911
            if (x>=cutoff) break;
#endif /* ! IU_B911 */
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
    }

    // Minimize the horizontal footprint and optionally bias towards a fabric
    // edge. Probe exact box contacts as well as a grid, then refine locally.
    Placed place(const Layout& a, const vector<int>& ids, const Placed& b, bool free_turn,
#ifndef IU_B911
                 int levels, double weight, bool top) {
#else /* IU_B911 */
                 int levels, double weight, bool top, ScanCache& memo) {
#endif /* IU_B911 */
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
#ifdef IU_B911
            mask.index(obs,W);
            block_max.resize(mask.stride);
            double max_last=-INF;
            for(int z=0;z<mask.stride;++z){
                for(int j=64*z;j<std::min((int)obs.size(),64*(z+1));++j)
                    max_last=std::max(max_last,obs[j].last);
                block_max[z]=max_last;
            }
#endif /* IU_B911 */
            auto probe=[&](double y) {
                double penalty = weight*(top? W-h.y-y : y-h.y);
                if (cost<=h.x+penalty+EPS) return;
#ifndef IU_B911
                double x=free_x(h.x,y,cost-penalty);
#else /* IU_B911 */
                double x=memo.query(a,shape,h,y,cost-penalty,[&](double lower){return free_x(lower,y,cost-penalty);});
                if(tight && x+penalty<cost-EPS)
                    penalty+=tight*space(x,y,h);
#endif /* IU_B911 */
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
#ifndef IU_B911
    void fill(Layout& a, const vector<int>& todo, int style, int levels) {
#else /* IU_B911 */
    // Previously inserted pieces never move during one call to fill.
    // If an appended piece no longer fits strictly inside the first run's
    // length, this second run cannot win regardless of the remaining pieces.
    bool fill(Layout& a, const vector<int>& todo, int style, int levels,
              double beat=INF, double* rejected=nullptr) {
#endif /* IU_B911 */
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
#ifdef IU_B911
        ScanCache memo(search,todo);
#endif /* IU_B911 */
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
#ifndef IU_B911
            a[i]=place(a,ids,a[i],angle<0,levels,weight,top);
#else /* IU_B911 */
            a[i]=place(a,ids,a[i],angle<0,levels,weight,top,memo);
            ++memo.phase;
            if (a[i].end()>=beat) {
                if(rejected)*rejected=static_cast<double>(memo.phase);
                return false;
            }
#endif /* IU_B911 */
            ids.insert(std::lower_bound(ids.begin(),ids.end(),i,less),i);
        }
#ifdef IU_B911
        return true;
#endif /* IU_B911 */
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
