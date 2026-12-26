#pragma once
#include "place.hpp"
#include <deque>
#ifdef IU_ENERGY_AVX2
#ifndef __AVX2__
#error "IU_ENERGY_AVX2 requires an AVX2 target"
#endif
#include <immintrin.h>
#endif

namespace iu {

// Project onto the boundary of the outer no-fit band. Interior notches in a
// piece are possible. Neither convexity nor a unique contact is assumed.
struct Projection {
    V d{};
    double best=INF;
#ifdef IU_ENERGY_HINT
    // The same near pair often survives several line-search evaluations.
    // Each hint belongs to one side of one pair and dies on rebuild.
    unsigned* hints=nullptr;
    unsigned index(const Profile& p,double y,int side) const {
        if (!hints) return p.index(y);
        unsigned& last=hints[side];
        const auto& segments=p.segments;
        int cell=std::clamp(int((y+p.half)*p.scale),0,Profile::BINS-1);
        unsigned i=p.first[cell];
        // Only jump over segments Profile::index would have skipped.
        // Upper bounds are sorted. Preserve <= at a horizontal ledge.
        if (last>i && segments[last-1].hi<=y) i=last;
        while (i+1<segments.size() && segments[i].hi<=y) ++i;
        return last=i;
    }
#elif defined(IU_ENERGY_AVX2) || defined(IU_ENERGY_CONTROL)
    static unsigned index(const Profile& p,double y,int) { return p.index(y); }
#endif
    void update(V z) {
        double q=z.norm2();
        if (q<best) {best=q; d=z;}
    }
    void edge(V z,V along,double sign) {
        double q=along.norm2();
        double r=q>0 ? std::clamp(z.dot(along)/q,0.,1.) : 0.;
        update((z-along*r)*sign);
    }
    void side(const Profile& p, V r, int k, double sign) {
        const auto& a=p.segments;
        auto segment=[&](int i) {
            const auto& s=a[i];
            edge({r.x-s.x0,r.y-s.lo},{s.x1-s.x0,s.hi-s.lo},sign);
            // A horizontal ledge at a concavity can cause a jump in x(y).
            if (i && std::abs(s.x0-a[i-1].x1)>EPS) {
                double l=std::min(s.x0,a[i-1].x1);
                double h=std::max(s.x0,a[i-1].x1);
                update(V{r.x-std::clamp(r.x,l,h),r.y-s.lo}*sign);
            }
        };
        segment(k);
        for (int i=k+1; i<int(a.size()); ++i) {
            double dy=a[i].lo-r.y;
            if (dy*dy>=best) break;
            segment(i);
        }
        for (int i=k-1; i>=0; --i) {
            double dy=r.y-a[i].hi;
            if (dy*dy>=best) break;
            segment(i);
        }
    }
    void cap(double x0,double x1,V r) {
        if (r.y*r.y>=best) return;
        if (x0>x1) std::swap(x0,x1);
        update({r.x-std::clamp(r.x,x0,x1),r.y});
    }
    bool inside(const Band& band,V p) {
        const auto& l=*band.left;
        const auto& r=*band.right;
#if defined(IU_ENERGY_HINT) || defined(IU_ENERGY_AVX2) || defined(IU_ENERGY_CONTROL)
        int ir=index(r,p.y,0);
        if (p.x>=r.segments[ir].x(p.y)) return false;
        int il=index(l,-p.y,1);
#else
        int ir=r.index(p.y);
        if (p.x>=r.segments[ir].x(p.y)) return false;
        int il=l.index(-p.y);
#endif
        if (-p.x>=l.segments[il].x(-p.y)) return false;
        cap(-l.segments.back().x1,r.segments.front().x0,{p.x,p.y+r.half});
        cap(-l.segments.front().x0,r.segments.back().x1,{p.x,p.y-r.half});
        if (p.x>=0) {
            side(r,p,ir,1.);
#if defined(IU_C_PROJ) || defined(IU_C_CPU)
            if (!l.may_improve(-p.x,best)) return true;
#endif
            side(l,-p,il,-1.);
        } else {
            side(l,-p,il,-1.);
#if defined(IU_C_PROJ) || defined(IU_C_CPU)
            if (!r.may_improve(p.x,best)) return true;
#endif
            side(r,p,ir,1.);
        }
        return true;
    }
};

// With y fixed, one side of each forbidden interval gives a difference
// constraint on x. Its transitive closure moves the strip's right wall left.
// This is exact for a chosen ordering of the conservative intervals only.
inline bool compress_axis(Search& s,Layout& a,bool vertical=false,bool reverse=false) {
    struct Arc {int i,j; double d;};
    vector<Arc> edges;
    int n=s.n;
    vector<double> x(n), y(n), half(n), across(n), trial(n);
    int axis=vertical;
    double limit=vertical ? s.W : Search::length(a);
    for (int i=0; i<n; ++i) {
        V p=vertical?a[i].p.swapped():a[i].p;
        V h=vertical?a[i].half.swapped():a[i].half;
        x[i]=reverse?limit-p.x:p.x;
        y[i]=p.y;
        half[i]=h.x;
        across[i]=h.y;
        trial[i]=s.spec[i].locked ? x[i] : half[i];
    }
    vector<int> order(n);
    std::iota(order.begin(),order.end(),0);
    std::sort(order.begin(),order.end(),[&](int i,int j){return x[i]<x[j];});
    edges.reserve(4*n);
    for (int u=0; u<n; ++u) {
        int i=order[u];
        for (int v=u+1; v<n; ++v) {
            int j=order[v];
            double dy=y[j]-y[i], dx=x[j]-x[i];
            if (std::abs(dy)>=across[i]+across[j]-EPS) continue;
            if (s.spec[i].locked && s.spec[j].locked) continue;
            // In a reversed sweep negate the relative x and exchange endpoints.
            Band f=s.table.get(a[i].id,a[j].id,axis);
            double hi=reverse?-f.lo(dy):f.hi(dy);
            double lo=reverse?-f.hi(dy):f.lo(dy);
            if (hi-dx<=dx-lo) edges.push_back({i,j,hi});
            else edges.push_back({j,i,-lo});
        }
    }
    for (int pass=0; pass<n; ++pass) {
        bool changed=false;
        for (Arc e:edges) {
            double to=trial[e.i]+e.d;
            if (to<=trial[e.j]+1e-9) continue;
            if (s.spec[e.j].locked || (vertical && to+half[e.j]>s.W+EPS)) return false;
            trial[e.j]=to;
            changed=true;
        }
        if (!changed) {
            for (int i=0; i<n; ++i) {
                double val=reverse?limit-trial[i]:trial[i];
                if (vertical) a[i].p.y=val;
                else a[i].p.x=val;
            }
            return true;
        }
    }
    return false;
}

using Field=vector<V>;
inline double inner(const Field& a,const Field& b) {
    double acc=0;
    for (size_t i=0; i<a.size(); ++i) acc+=a[i].dot(b[i]);
    return acc;
}
inline void add(Field& a,const Field& b,double w) {
    for (size_t i=0; i<a.size(); ++i) a[i]=a[i]+b[i]*w;
}

struct Energy {
    struct Near {
        int i, j;
        Band band;
        V half;
#ifdef IU_ENERGY_HINT
        unsigned hints[2]{};
#endif
    };
    Search& search;
    const Layout& a;
    int n;
    double L,W,skin;
    vector<Near> near;
    const double* weights=nullptr;
    double pressure=0., lower=0.;
    vector<double> front;
    // Minimize pressure * length + sum(max(0, end_i-length)^2)
    // analytically at every step. The envelope gradient is the gradient at
    // the minimizing length, including when several pieces share the edge.
    double moving_edge(const Field& x) {
        double hi=lower;
        for (int i=0;i<n;++i) hi=std::max(hi,x[i].x+a[i].half.x);
        double limit=hi-pressure*.5;
        if (limit<lower && hi<=lower) return lower;
        front.clear();
        for (int i=0;i<n;++i) {
            double e=x[i].x+a[i].half.x;
            if (e>limit) front.push_back(e);
        }
        std::sort(front.begin(),front.end(),std::greater<double>());
        double total=-.5*pressure;
        int m=0;
        for (double v:front) {
            if (m && v<=limit) break;
            total+=v;
            limit=total/++m;
        }
        return std::max(limit,lower);
    }
    Field reference;
    vector<int> order;
    // Tiny extra space is only for the numerical optimizer, never a cutting
    // gap imposed on the instance. Exact contacts remain allowed on output.
    static constexpr double factor=1.000015;

    Energy(Search& s,const Layout& layout,double target) :search(s),a(layout),n(s.n),
        L(target),W(s.W),skin(std::max(.01, .012*W)),order(n) {
        std::iota(order.begin(),order.end(),0);
        near.reserve(5*n);
    }

    void rebuild(const Field& x) {
        reference=x;
        near.clear();
        std::sort(order.begin(),order.end(),[&](int i,int j) {
            return x[i].x-factor*a[i].half.x < x[j].x-factor*a[j].half.x;
        });
        for (int u=0;u<n;++u) {
            int i=order[u];
            for (int v=u+1;v<n;++v) {
                int j=order[v];
                V lim=(a[i].half+a[j].half)*factor;
                if (x[j].x-x[i].x>lim.x+skin) break;
                if (std::abs(x[j].y-x[i].y)>lim.y+skin) continue;
                if (search.spec[i].locked && search.spec[j].locked) continue;
                near.push_back({i,j,search.table.get(a[i].id,a[j].id),lim});
            }
        }
    }

#ifdef IU_ENERGY_AVX2
    // Pack (dx0,dy0,dx1,dy1). Only the box filter runs in parallel.
    // Scalar projection, tie-breaking, summation and writes stay ordered,
    // even for adjacent pairs sharing a piece.
    template<class Visit> void batched_near(const Field& x,Visit visit) {
        auto pack=[](V a,V b) { return _mm256_setr_pd(a.x,a.y,b.x,b.y); };
        size_t i=0;
        for (;i+1<near.size();i+=2) {
            auto& a=near[i];
            auto& b=near[i+1];
            auto delta=_mm256_sub_pd(pack(x[a.j],x[b.j]),pack(x[a.i],x[b.i]));
            auto mag=_mm256_andnot_pd(_mm256_set1_pd(-0.),delta);
            auto reject=_mm256_cmp_pd(mag,pack(a.half,b.half),_CMP_GE_OQ);
            int mask=_mm256_movemask_pd(reject);
            double d[4];
            _mm256_storeu_pd(d,delta);
            if (!(mask&3)) visit(a,V{d[0],d[1]});
            if (!(mask&12)) visit(b,V{d[2],d[3]});
        }
        if (i<near.size()) {
            auto& a=near[i];
            V d=x[a.j]-x[a.i];
            if (!(std::abs(d.x)>=a.half.x || std::abs(d.y)>=a.half.y)) visit(a,d);
        }
    }
#endif

    double operator()(const Field& x, Field& g) {
        ++search.evals;
        double sum=0;
        if (pressure>0) {
            L=moving_edge(x);
            sum=2.*pressure*(L-lower);
        }
        if (reference.empty()) rebuild(x);
        for (int i=0;i<n;++i) {
            if ((x[i]-reference[i]).norm2()>skin*skin*0.249) {
                rebuild(x);
                break;
            }
        }
        for (int i=0;i<n;++i) {
            V p=x[i], h=a[i].half;
            V t{std::min(0.,p.x-h.x)+std::max(0.,p.x+h.x-L),
                std::min(0.,p.y-h.y)+std::max(0.,p.y+h.y-W)};
            double mult=weights ? 2.*weights[i*n+i] : 2.;
            g[i]=t*mult;
            sum+=mult*t.norm2();
        }
#if defined(IU_ENERGY_HINT) || defined(IU_ENERGY_AVX2) || defined(IU_ENERGY_CONTROL)
        // The matched scalar control uses the same callback as both trials.
        auto accumulate=[&](Near& k,V d) {
#else
        for (auto& k:near) {
            V d=x[k.j]-x[k.i];
            if (std::abs(d.x)>=k.half.x || std::abs(d.y)>=k.half.y) continue;
#endif
            Projection proj;
#ifdef IU_ENERGY_HINT
            proj.hints=k.hints;
#endif
            if (proj.inside(k.band,d*(1./factor))) {
                V diff=proj.d*factor;
                double mult=weights ? weights[k.i*n+k.j] : 1.;
                sum+=diff.norm2()*mult;
                diff=diff*mult;
                g[k.i]=g[k.i]-diff;
                g[k.j]=g[k.j]+diff;
            }
#if defined(IU_ENERGY_HINT) || defined(IU_ENERGY_AVX2) || defined(IU_ENERGY_CONTROL)
        };
#ifdef IU_ENERGY_AVX2
        batched_near(x,accumulate);
#else
        for (auto& k:near) {
            V d=x[k.j]-x[k.i];
            if (std::abs(d.x)>=k.half.x || std::abs(d.y)>=k.half.y) continue;
            accumulate(k,d);
        }
#endif
#else
        }
#endif
        for (int i=0;i<n;++i) if (search.spec[i].locked) g[i]={};
        return 0.5*sum;
    }

    struct Step {
        Field dx,dg;
        double scale,alpha;
        explicit Step(int n):dx(n),dg(n),scale(0),alpha(0){}
    };

#ifdef IU_E_RING
    // Retain the eight vector pairs across iterations. Discard the oldest
    // *before* checking curvature, just like pop_front/emplace/pop_back.
    struct History {
        vector<Step> pool;
        int first=0,used=0;
        History() { pool.reserve(8); }
        Step& operator[](int i) { return pool[(first+i)&7]; }
        int size() const { return used; }
        void pop_front() { first=(first+1)&7; --used; }
        void pop_back() { --used; }
        Step& emplace_back(int n) {
            if (used==int(pool.size())) pool.emplace_back(n);
            return (*this)[used++];
        }
    };
#endif

    // Limited-memory BFGS with a backtracking line search. A nonconvex
    // overlap penalty is deliberately kept separate from the feasibility gate.
    double solve(Layout& out,int iterations) {
        Field x(n),g(n),d(n),tx(n),tg(n);
        for (int i=0;i<n;++i) x[i]=a[i].p;
        double loss=(*this)(x,g), step=.25;
        int flat=0;
#ifdef IU_E_RING
        History history;
#else
        std::deque<Step> history;
#endif
        for (int iter=0; iter<iterations && loss>1e-12; ++iter) {
            if (iter%8==0 && search.expired()) break;
            d=g;
#ifdef IU_E_RING
            for (int j=int(history.size())-1;j>=0;--j) {
                auto& h=history[j];
                h.alpha=h.scale*inner(d,h.dx);
                add(d,h.dg,-h.alpha);
            }
            for (V& p:d) p=p*step;
            for (int j=0;j<int(history.size());++j) {
                auto& h=history[j];
                add(d,h.dx,h.alpha-h.scale*inner(d,h.dg));
            }
#else
            for (auto it=history.rbegin();it!=history.rend();++it) {
                it->alpha=it->scale*inner(d,it->dx);
                add(d,it->dg,-it->alpha);
            }
            for (V& p:d) p=p*step;
            for (auto& h:history) add(d,h.dx,h.alpha-h.scale*inner(d,h.dg));
#endif
            double descent=inner(d,g);
            if (!(descent>1e-15)) break;
            double next=loss, k=1.;
            for (int l=0;l<15;++l) {
                tx=x;
                add(tx,d,-k);
                next=(*this)(tx,tg);
                if (next<=loss-0.0001*k*descent) break;
                k*=.5;
            }
            if (!(next<loss)) break;
            if (history.size()==8) history.pop_front();
            auto& h=history.emplace_back(n);
            for (int i=0;i<n;++i) {
                h.dx[i]=tx[i]-x[i];
                h.dg[i]=tg[i]-g[i];
            }
            double curvature=inner(h.dx,h.dg);
            if (curvature>1e-13) {
                h.scale=1./curvature;
                step=std::clamp(curvature/inner(h.dg,h.dg),0.001,4.);
            } else history.pop_back();
            tx.swap(x);
            tg.swap(g);
            if (next>loss*(1.-1e-8)) ++flat;
            else flat=0;
            loss=next;
            if (flat>=5) break;
        }
        for (int i=0;i<n;++i) if (!search.spec[i].locked) {
            V h=a[i].half;
            out[i].p={std::max(h.x, x[i].x),std::max(h.y,std::min(x[i].y,W-h.y))};
        }
        return loss;
    }
};

inline double lower_bound(const Search& s, const Layout& a) {
    double lower=0., area=0.;
    for (int i=0;i<s.n;++i) {
        area+=s.table.shapes[0][a[i].id].area;
        lower=std::max(lower,s.spec[i].locked ? a[i].end() : 2*a[i].half.x);
    }
    return std::max(lower, area/s.W);
}

// Reconcile an initially infeasible layout, e.g. after a mixed-size
// substitution or a CUDA batch. Let the length grow when that is cheaper
// than moving obstructed pieces. Return only checked feasible arrangements.
inline Layout reconcile(Search& s,Layout a,int passes) {
    const double lower=lower_bound(s,a);
    double best=INF;
    Layout saved;
    auto record=[&](const Layout& b) {
        double len=Search::length(b);
        if (len+1e-8<best && s.feasible(b)) {
            best=len;
            saved=b;
        }
    };
    record(a);
    double force=s.W*(.002+.005*s.random());
    int stages=std::clamp(passes,3,8);
    const double ratio=std::pow(.00004,1./(stages-1));
    for (int i=0; i<stages && !s.expired(); ++i) {
        Energy f(s,a,Search::length(a));
        f.lower=lower;
        f.pressure=force;
        f.solve(a,i==0?140:90);
        if (i+1>=stages) record(a);
        Layout b=a;
        if (compress_axis(s,b)) record(b);
        force*=ratio;
    }
    return saved;
}

inline Layout polish(Search& s,Layout a,int passes) {
    const double lower=lower_bound(s,a);
    const double start=Search::length(a);
    bool valid=s.feasible(a);
    double best=valid ? start : INF;
    Layout saved=valid?a:Layout{};
    if (compress_axis(s,a) && Search::length(a)<best && s.feasible(a)) {
        best=Search::length(a);
        saved=a;
    }
    if (!saved.empty()) a=saved;
    double width=Search::length(a);
    double gap=.035*width;
    for (int pass=0;pass<passes && !s.expired() && width>lower+EPS;++pass) {
        double target=std::max(lower,width-gap);
        Layout b=a;
        double center=s.random()*width;
        for (int i=0;i<s.n;++i) if (!s.spec[i].locked) {
            V& p=b[i].p;
            if ((pass%3)==2) p.x-=std::clamp(p.x-center,0.,width-target);
            else p.x=std::max(b[i].half.x,p.x*(target/width));
        }
        Energy energy(s,b,target);
        energy.solve(b, 110);
        bool ok=compress_axis(s,b);
        double len=Search::length(b);
        if (ok && len<best-1e-7 && s.feasible(b)) {
            double gain=width-len;
            best=width=len;
            saved=a=std::move(b);
            gap=std::min(width*.045,std::max(gap*.65,1.4*gain));
        } else {
            gap*=.5;
        }
        if (gap<1e-6*s.W) break;
    }
    return saved;
}
} // namespace iu
