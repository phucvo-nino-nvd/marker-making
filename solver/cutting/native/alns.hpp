#pragma once
#include "relax.hpp"

namespace iu {

// Style 17. One operator pair per short call, chosen by the Python controller.
// Only complete arrangements leave this search. Keep a separate, occasionally
// longer walk so that two successive removals can change the contact graph.
struct AdaptiveRepair {
    Search& s;
    Insertion insert;
    vector<int> keep, todo;
    vector<std::pair<double,double>> spans;
    explicit AdaptiveRepair(Search& search) : s(search), insert(s) {
        keep.reserve(s.n);
        todo.reserve(s.n);
        spans.reserve(s.n);
    }

    // A half-turn of the *coordinate frame* lets either end be reconstructed.
    // The inverse below restores fixed angles even if the new length differs.
    void reverse(Layout& a, double length) {
        for (auto& b:a) {
            b.p={length-b.p.x,s.W-b.p.y};
            b.id^=1;
        }
    }

    void remove(Layout& a, int op, int k, double length) {
        vector<std::pair<double,int>> rank;
        rank.reserve(s.n);
        double cut=length*(.18+.64*s.random());
        for (int i=0;i<s.n;++i) {
            auto& p=a[i];
            double key=length-p.end();                         // right fringe
            if (op==1) key=std::min(p.start(),key);            // both fringes
            if (op==2) key=std::abs(p.p.x-cut)-p.half.x;       // straddling a cut
            rank.emplace_back(key,i);
        }
        std::partial_sort(rank.begin(),rank.begin()+k,rank.end());
        todo.clear();
        keep.clear();
        double left=0., right=length, origin=length;
        for (int j=0;j<s.n;++j) {
            int i=rank[j].second;
            if (j<k) {
                todo.push_back(i);
                continue;
            }
            keep.push_back(i);
            origin=std::min(origin,a[i].start());
            if (a[i].p.x<cut) left=std::max(left,a[i].end());
            else right=std::min(right,a[i].start());
        }
        // Join intact blocks only across a genuinely empty interval.
        double gap=(op==2 && left>0.) ? std::max(0.,right-left) : 0.;
        for (int i:keep) a[i].p.x-=origin+(a[i].p.x>=cut ? gap : 0.);

        vector<double> priority(s.n);
        double noise=.1+.85*s.random();
        for (int i:todo)
            priority[i]=s.table.shapes[0][a[i].id].area*(1.+noise*(2.*s.random()-1.));
        std::sort(todo.begin(),todo.end(),[&](int i,int j){return priority[i]>priority[j];});
    }

    // Intervals are forbidden x coordinates of the new centre at a sampled y.
    // The soft repair may use a narrow *negative* gap, relying on subsequent
    // joint separation. Its cost is a proxy, never a feasibility certificate.
    double cavity(double y,double lo,double hi,double bias,double& x) {
        spans.clear();
        ++s.probes;
        for (const auto& o:insert.obs) {
            double dy=y-o.y;
            if (std::abs(dy)>=o.hh-EPS) continue;
            ++s.pairs;
            double l=o.x+o.band.lo(dy),r=o.x+o.band.hi(dy);
            if (r>lo+EPS && l<hi-EPS) spans.emplace_back(l,r);
        }
        std::sort(spans.begin(),spans.end());
        double front=lo, best=INF;
        auto test=[&](double edge) {
            double z=std::clamp(front<=edge ? front : (front+edge)*.5,lo,hi);
            double cost=std::max(0.,front-edge)+bias*(z-lo);
            if (cost<best) {best=cost;x=z;}
        };
        for (auto [l,r]:spans) {
            if (r<=front+EPS) continue;
            test(l);
            front=r;
        }
        test(hi);
        return best;
    }

    bool repair(Layout& a, bool soft, double target) {
        auto less=[&](int i,int j){return a[i].start()<a[j].start();};
        std::sort(keep.begin(),keep.end(),less);
        double bias=.002+.026*s.random();
        int levels=s.n>160 ? 24 : 44;
        for (int i:todo) {
            if (s.expired()) return false;
            const Placed b=a[i];
            V h=b.half;
            double ceiling=s.W-h.y;
            double best=INF;
            bool turn=s.spec[i].turn<0 && s.spec[i].group<0;
            for (int flip=0;flip<=int(turn);++flip) {
                int id=b.id^flip;
                insert.obs.clear();
                for (int j:keep) {
                    if ((insert.obs.size()&15)==0 && s.expired()) return false;
                    const auto& q=a[j];
                    insert.obs.push_back({q.p.x,q.p.y,q.start()-h.x,q.end()+h.x,
                                          q.half.y+h.y,s.table.get(q.id,id)});
                }
                auto probe=[&](double y) {
                    if (y<h.y-EPS || y>ceiling+EPS) return;
                    double x=h.x;
                    double score=soft ? cavity(y,h.x,std::max(h.x,target-h.x),bias,x)
                                      : (x=insert.free_x(h.x,y,best));
                    if (score<best-EPS) {
                        best=score;
                        a[i]={{x,y},h,id};
                    }
                };
                probe(b.p.y);
                probe(h.y);
                probe(ceiling);
                double step=(ceiling-h.y)/levels;
                double offset=s.random();
                for (int k=0;k<levels;++k) {
                    if ((k&7)==0 && s.expired()) return false;
                    probe(h.y+step*(k+offset));
                }
                // Box contacts matter for exact tangencies missed by the grid.
                int stride=std::max(1,int(keep.size())/20);
                for (int j=s.pick(stride);j<int(keep.size());j+=stride) {
                    const auto& q=a[keep[j]];
                    probe(q.p.y+q.half.y+h.y);
                    probe(q.p.y-q.half.y-h.y);
                }
                for (double d=step*.5;d>.02 && id==a[i].id;d*=.5) {
                    double y=a[i].p.y;
                    probe(y-d);
                    probe(y+d);
                }
            }
            keep.insert(std::lower_bound(keep.begin(),keep.end(),i,less),i);
        }
        return !s.expired();
    }

    Layout run(const Layout& initial,int code) {
        if (s.n<2 || code<1 || code>6) return {};
        for (const auto& spec:s.spec) if (spec.locked) return {};
        int op=(code-1)/2;
        bool soft=(code-1)%2;
        Layout saved, walk=initial;
        double best=Search::length(initial), lower=lower_bound(s,initial);
        int age=0;
        while (!s.expired() && best>lower+EPS) {
            if (++age>4) {walk=saved.empty()?initial:saved; age=1;}
            Layout a=walk;
            double length=Search::length(a);
            bool reversed=s.pick(2);
            if (reversed) reverse(a,length);
            int k=std::min(s.n-1,2+s.pick(std::min(20,2+int(std::sqrt(s.n)))));
            remove(a,op,k,length);
            double target=std::max(lower,best-s.W*(.001+.020*s.random()));
            if (!repair(a,soft,target)) break;
            double raw=Search::length(a);
            if (reversed) reverse(a,raw);
            if (raw>best+.16*s.W) continue;
            // Keep exact, feasible wins, including zero-clearance rectangles.
            if (!soft && raw<best-1e-7 && s.feasible(a)) {
                saved=walk=a;
                best=raw;
                age=0;
                if (best<=lower+EPS) break;
            }
            if (s.expired()) break;
            Energy(s,a,target).solve(a,90);
            if (s.expired()) break;
            if (!compress_axis(s,a)) continue;
            double length2=Search::length(a);
            if (length2>best+.018*s.W || !s.feasible(a)) continue;
            if (length2<best-1e-7) {
                saved=walk=a;
                best=length2;
                age=0;
            } else if (s.random()<.45) walk=std::move(a);
        }
        return saved;
    }
};

} // namespace iu
