#pragma once
#include "assign.hpp"
#include "escape4d.hpp"
#ifdef IU_E_LOAD_AVX2
#ifndef __AVX2__
#error "IU_E_LOAD_AVX2 requires an AVX2 target"
#endif
#include <immintrin.h>
#endif

namespace iu {

// A feasible incumbent and a separate, possibly infeasible, working layout.
// Shorten the strip and release jams by changing the identities, order or
// locations of overloaded pieces before a joint continuous optimization.
struct Neighborhood {
    Search& s;
    Insertion insert;
    const int n;
    double lower,limit,best;
    Layout saved;
    vector<int> ids;
    vector<double> stress;
#ifdef IU_E_LOAD_AVX2
    vector<double> centres,radii;
#endif
    vector<Obstacle> nearby;
    vector<std::pair<double,double>> spans;
    explicit Neighborhood(Search& ss):s(ss),insert(ss),n(ss.n),stress(n) {
        ids.reserve(n); spans.reserve(n);
    }
    bool free_turn(int i) const {
        return s.spec[i].turn<0 && s.spec[i].group<0;
    }
    double area(const Layout& a,int i) {
        return s.table.shapes[0][a[i].id].area;
    }

    // Approximate per-piece load in the fixed-length separation problem.
    // Even a sub-mm violation can be a decisive link in a long contact chain.
    double load(const Layout& a) {
        std::fill(stress.begin(),stress.end(),0.);
        double sum=0.;
#ifdef IU_E_LOAD_AVX2
        centres.resize(n);
        radii.resize(n);
#endif
        for (int i=0;i<n;++i) {
            V p=a[i].p,h=a[i].half;
            double wall=std::max(0.,a[i].end()-limit);
            sum+=wall*wall;
            stress[i]+=wall*wall;
#ifdef IU_E_LOAD_AVX2
            auto visit=[&](int j) {
                V d=p-a[j].p, q=h+a[j].half;
                if (std::abs(d.x)>=q.x || std::abs(d.y)>=q.y) return;
#else
            for (int j=0;j<i;++j) {
                V d=p-a[j].p, q=h+a[j].half;
                if (std::abs(d.x)>=q.x || std::abs(d.y)>=q.y) continue;
#endif
                Projection pr;
                if (pr.inside(s.table.get(a[j].id,a[i].id),d)) {
                    stress[i]+=pr.best;
                    stress[j]+=pr.best;
                    sum+=pr.best;
                }
#ifdef IU_E_LOAD_AVX2
            };
            int j=0;
            // The strip is long in x. Reject four disjoint boxes at once,
            // keeping exact scalar geometry, cache access and addition order.
            centres[i]=p.x;
            radii[i]=h.x;
            const auto px=_mm256_set1_pd(p.x),hx=_mm256_set1_pd(h.x);
            for (;j+3<i;j+=4) {
                auto dx=_mm256_sub_pd(px,_mm256_loadu_pd(centres.data()+j));
                auto ax=_mm256_andnot_pd(_mm256_set1_pd(-0.),dx);
                auto r=_mm256_add_pd(hx,_mm256_loadu_pd(radii.data()+j));
                int mask=15^_mm256_movemask_pd(_mm256_cmp_pd(ax,r,_CMP_GE_OQ));
                for (;mask;mask&=mask-1) visit(j+__builtin_ctz(unsigned(mask)));
            }
            for (;j<i;++j) visit(j);
#else
            }
#endif
        }
        return sum;
    }

    int choose(const Layout& a) {
        int winner=-1;
        double top=-1.;
        double power=s.random()*.9;
        for (int i=0;i<n;++i) if (!s.spec[i].locked) {
            double value=(1.e-15+stress[i])*std::pow(area(a,i)+1.,-power);
            // Exponential race, preferentially but not invariably small parts.
            double score=value/std::max(1.e-10,-std::log(std::max(1.e-12,s.random())));
            if (score>top) {winner=i;top=score;}
        }
        return winner;
    }

    // Find a physically different cavity at a horizontal scanline. A negative
    // gap encodes an overlap in the exploration state and is repaired later.
    // Explicitly including exact box contacts preserves rectangular pockets.
    void relocate(Layout& a,int i,int levels) {
        Placed item=a[i];
        const V h=item.half;
        double minY=h.y,maxY=s.W-h.y;
        double minX=h.x,maxX=limit-h.x;
        if (maxX<minX || maxY<minY) return;
        ids.clear();
        insert.events.clear();
        for (int j=0;j<n;++j) if (i!=j) {
            ids.push_back(j);
            double y0=a[j].p.y-a[j].half.y-h.y;
            double y1=a[j].p.y+a[j].half.y+h.y;
            if (y0>=minY) insert.events.push_back(y0);
            if (y1<=maxY) insert.events.push_back(y1);
        }
        Placed solution=item;
        double cost=INF;
        bool early=s.pick(2);
        double radius=(.15+.65*s.random())*std::max(h.x,h.y);
        double weight=.0001+.00035*s.random();
        double start=s.random();
        for (int flip=0;flip<=int(free_turn(i));++flip) {
            int id=item.id^flip;
            insert.prepare(a,ids,h,id);
            auto sweep=[&](double y) {
                spans.clear();
#if defined(IU_C_SCAN) || defined(IU_C_CPU)
                for (const auto& o:insert.scanline(y)) {
#else
                for (const auto& o:insert.obs) {
#endif
                    double d=y-o.y;
                    if (std::abs(d)>=o.hh-EPS) continue;
                    double l=o.x+o.band.lo(d),r=o.x+o.band.hi(d);
                    if (l<maxX && r>minX) spans.emplace_back(l,r);
                }
                std::sort(spans.begin(),spans.end());
                double frontier=minX;
                auto probe=[&](double lo,double hi) {
                    double x=hi>lo?(early?lo:hi):std::clamp(.5*(lo+hi),minX,maxX);
                    double penalty=std::max(0.,lo-hi);
                    if (penalty>=cost) return;
                    V v{x,y};
                    if (!flip && (item.p-v).norm2()<radius*radius) return;
                    double val=penalty+weight*(early?x:limit-x)+s.random()*.05;
                    if (val<cost) {
                        cost=val;
                        solution={v,h,id};
                    }
                };
                for (auto [l,r]:spans) {
                    if (r<=frontier) continue;
                    probe(frontier,l);
                    frontier=r;
                }
                probe(frontier,maxX);
            };
            for (int level=0;level<levels;++level)
                sweep(minY+(maxY-minY)*((level+start)/levels));
            sweep(minY);sweep(maxY);
            int count=std::min(levels,int(insert.events.size()));
            for (int q=0;q<count;++q)
                sweep(insert.events[s.pick(int(insert.events.size()))]);
        }
        a[i]=solution;
    }

    void exchange(Layout& a,int i) {
        int other=-1;
        double top=INF;
        V h=a[i].half;
        for (int j=0;j<n;++j) if (j!=i && !s.spec[j].locked && (a[j].id/2!=a[i].id/2)) {
            V q=a[j].half;
            double u=(q.x-h.x)/(q.x+h.x),v=(q.y-h.y)/(q.y+h.y);
            double w=std::abs(area(a,j)-area(a,i))/(area(a,j)+area(a,i));
            double score=(u*u+v*v+w*w+1.e-4)*(.005+s.random());
            if (score<top) {top=score;other=j;}
        }
        if (other<0) return;
        std::swap(a[i].p,a[other].p);
        if (free_turn(i) && free_turn(other) && s.pick(5)) {
            int diff=(a[i].id^a[other].id)&1;
            a[i].id^=diff; a[other].id^=diff;
        } else if (free_turn(i) && !s.pick(2)) a[i].id^=1;
    }

    void patch(Layout& a,int center) {
        vector<std::pair<double,int>> distance;
        V v=a[center].p;
        double scale=.25+3.*s.random();
        for (int i=0;i<n;++i) if (!s.spec[i].locked) {
            V d=v-a[i].p;
            double cost=(d.x*d.x+scale*d.y*d.y)*(.2+s.random());
            distance.emplace_back(cost,i);
        }
        int k=std::min<int>(distance.size(),3+s.pick(14));
        std::partial_sort(distance.begin(),distance.begin()+k,distance.end());
        vector<int> todo;
        for (int j=0;j<k;++j) todo.push_back(distance[j].second);
        vector<double> keys(n);
        for (int i:todo) keys[i]=area(a,i)*(.2+1.8*s.random());
        std::sort(todo.begin(),todo.end(),[&](int i,int j){return keys[i]>keys[j];});
        insert.fill(a,todo,4,56);
    }

    bool record(const Layout& a) {
        double length=Search::length(a);
        if (length<best-1e-7 && s.feasible(a)) {
            best=length;
            saved=a;
            return true;
        }
        return false;
    }

    bool extract(const Layout& a) {
        if (record(a)) return true;
        Layout b=a;
        return compress_axis(s,b) && record(b);
    }

    Layout run(Layout a,int iterations,bool assignment=false) {
        best=INF;
        lower=lower_bound(s,a);
        record(a);
        if (saved.empty()) {
            Layout trial=reconcile(s,a,4);
            if (trial.empty() || !record(trial)) return {};
        }
        int stall=0;
        const bool active=assignment && escape4d::enabled() && n>=2;
        const auto policy=active ? escape4d::mode() : escape4d::Mode::original;
        const bool escape=active && n<=(policy==escape4d::Mode::large ? 640 : 256);
#ifdef IU_E_STRESS
        vector<double> prior(n);
#endif
        double scale=.006+.025*s.random(),score=INF;
        Layout working;
        for (int t=0;t<iterations && !s.expired() && best>lower+EPS;++t) {
            if (working.empty() || stall>=6) {
                if (stall>=6) scale=scale>.002 ? scale*.45 : .004+.016*s.random();
                limit=std::max(lower,best-s.W*scale);
                working=saved;
                double cut=s.random()*best;
                bool uniform=s.pick(2);
                for (int i=0;i<n;++i) if (!s.spec[i].locked) {
                    V& v=working[i].p;
                    if (uniform) v.x*=limit/best;
                    else v.x-=std::clamp(v.x-cut,0.,best-limit);
                }
                Energy(s,working,limit).solve(working,135);
                score=load(working);
                stall=0;
                if (extract(working)) {
                    working.clear();
                    scale=std::min(.05,scale*1.2);
                    continue;
                }
            }
            Layout trial=working;
            int i=choose(working);
            if (i<0) break;
            bool pivot=false;
            if (escape && stall==4) {
                pivot=escape4d::pivot(s,trial,i,limit,policy,stress[i]);
                if (s.expired()) break;
#ifdef IU_D_ESCAPE_TRACE
                if (pivot) ++escape4d::pivots;
#endif
            }
            if (!pivot) {
                int method=s.pick(10);
                if (method<=4) relocate(trial,i,40+s.pick(60));
                else if (method<=6) {
                    if (!assignment || !Reassign(s,limit)(trial,i)) exchange(trial,i);
                }
                else if (method<=8) patch(trial,i);
                else if (free_turn(i)) trial[i].id^=1;
                else relocate(trial,i,48);
            }
            Energy(s,trial,limit).solve(trial,120);
            if (pivot && s.expired()) break;
#ifdef IU_E_STRESS
            // working and limit have not changed. Keep the last stress
            // vector until the trial has actually been accepted.
            prior.swap(stress);
#endif
            double val=load(trial);
            if (val<score+1.e-9 || val<.01 || stall>=4) {
                if (extract(trial)) {
                    scale=std::min(.05,scale*1.08);
                    working.clear();
                    stall=0;
                    continue;
                }
            }
            if (val<score-1e-10 || (val<=1.2*score+.0001 && s.pick(3)==0)) {
                if (val<.975*score) stall=0;
                else ++stall;
                working=std::move(trial);
                score=val;
            } else {
#ifdef IU_E_STRESS
                prior.swap(stress);
#else
                load(working);
#endif
                ++stall;
            }
        }
        return saved;
    }
};
} // namespace iu
