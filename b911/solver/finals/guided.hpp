#pragma once
#include "improve.hpp"

namespace iu {

// Guided separation for the two permitted orientations. Coordinates are always
// f64. Intermediate positions can overlap. The caller only sees a feasible best.
struct Guide : Neighborhood {
    struct Hit { int i,j; double d; };
    vector<double> weights;
    vector<Hit> hits;
    vector<double> priority;
    vector<int> active, penalized;
    int moved=0;

    explicit Guide(Search& search):Neighborhood(search),weights(n*n,1.),priority(n) {
        active.reserve(n); hits.reserve(n*3); penalized.reserve(20*n);
    }

    // Update a dynamic penalty associated with each persistent overlap. Raw
    // loss remains comparable between iterations and decides what to restore.
    double inspect(const Layout& a,bool change=true) {
        std::fill(stress.begin(),stress.end(),0.);
        hits.clear();
        double sum=0.,worst=0.;
        auto hit=[&](int i,int j,double d) {
            if (d<1.e-16) return;
            hits.push_back({i,j,d});
            worst=std::max(worst,d);
            sum+=d;
            double mult=d*weights[i*n+j];
            stress[i]+=mult;
            if (j!=i) stress[j]+=mult;
        };
        for (int i=0;i<n;++i) {
            const Placed& p=a[i];
            double wall=std::max(0.,p.end()-limit);
            hit(i,i,2.*wall*wall);
            for (int j=0;j<i;++j) {
                const auto& q=a[j];
                V d=p.p-q.p;
                if (std::abs(d.x)>=q.half.x+p.half.x ||
                    std::abs(d.y)>=q.half.y+p.half.y) continue;
                Projection r;
                if (r.inside(s.table.get(q.id,p.id),d)) hit(i,j,r.best);
            }
        }
        active.clear();
        for (int i=0;i<n;++i) if (!s.spec[i].locked && stress[i]>0.) active.push_back(i);
        if (change && worst>0.) {
            for (int k:penalized) {
                int i=k/n,j=k%n;
                weights[j*n+i]=weights[k]=1.+.962*(weights[k]-1.);
            }
            for (auto h:hits) {
                int k=h.i*n+h.j;
                if (weights[k]==1.) penalized.push_back(k);
                double rise=std::sqrt(h.d/worst);
                weights[h.j*n+h.i]=weights[k]=std::min(32.,weights[k]*(1.+.33*rise)+.04*rise);
            }
        }
        return sum;
    }

    // Per-item search uses the full nonconvex separation envelope, along with
    // an admissible cutoff (remaining loss terms are nonnegative).
    struct Destination {
        Placed block;
        double cost=INF;
        V descent{};
        double norm=1.;
    };
    Destination evaluate(const Layout& a,int i,Placed q,double cutoff) {
        ++s.probes;
        V delta{
            std::max(0.,q.half.x-q.p.x)-std::max(0.,q.end()-limit),
            std::max(0.,q.half.y-q.p.y)-std::max(0.,q.p.y+q.half.y-s.W)};
        double mult=2.*weights[i*n+i];
        Destination dest{q,mult*delta.norm2(),delta*mult,delta.norm2()>0.?mult:0.};
        if (dest.cost>=cutoff) return dest;
        for (int j:ids) {
            const auto& b=a[j];
            V d=q.p-b.p;
            if (std::abs(d.x)>=q.half.x+b.half.x ||
                std::abs(d.y)>=q.half.y+b.half.y) continue;
            ++s.pairs;
            Projection pr;
            if (!pr.inside(s.table.get(b.id,q.id),d)) continue;
            double w=weights[i*n+j];
            dest.cost+=w*pr.best;
            if (dest.cost>=cutoff) break;
            dest.descent=dest.descent-pr.d*w;
            dest.norm+=w;
        }
        return dest;
    }

    bool search_one(Layout& a,int i,int samples,bool diversify=false) {
        ids.clear();
        for (int j=0;j<n;++j) if (i!=j) ids.push_back(j);
        Placed orig=a[i];
        auto start=evaluate(a,i,orig,INF);
        if (!diversify && start.cost<1.e-13) return false;
        V range{std::max(0.,limit-2*orig.half.x),std::max(0.,s.W-2*orig.half.y)};
        bool turn=free_turn(i);
        // Keep a few diverse promising destinations, including the previous
        // pose unless the operation is intended to break a stalled topology.
        std::array<Destination,4> pool{};
        for (auto& d:pool) d.cost=INF;
        if (!diversify) pool.front()=start;
        double dist2=.08*std::min(orig.half.x*orig.half.x,orig.half.y*orig.half.y);
        auto offer=[&](Placed p) {
            if (diversify && (p.p-orig.p).norm2()<dist2 && p.id==orig.id) return;
            auto trial=evaluate(a,i,p,pool.back().cost);
            if (trial.cost>=pool.back().cost) return;
            int slot=3;
            for (int j=0;j<4;++j) {
                const auto& q=pool[j];
                if (q.cost==INF) break;
                if (q.block.id==p.id && (q.block.p-p.p).norm2()<dist2) {
                    if (trial.cost>=q.cost) return;
                    slot=j;
                    break;
                }
            }
            pool[slot]=trial;
            for (;slot && pool[slot].cost<pool[slot-1].cost;--slot)
                std::swap(pool[slot],pool[slot-1]);
        };
        if (turn) {
            Placed flipped=orig;
            flipped.id^=1;
            offer(flipped);
        }
        if (pool[0].cost>0.) {
            // Horizontal cavity search is useful for thin and long pieces.
            // Reuse the scanline implementation without changing this state.
            relocate(a,i,20+s.pick(22));
            Placed hole=a[i];
            a[i]=orig;
            offer(hole);
        }
        for (int q=0;q<samples && pool[0].cost>1.e-16;++q) {
            Placed p=orig;
            if (turn && s.pick(2)) p.id^=1;
            if (q%5==0) {
                double step=std::min(orig.half.x,orig.half.y)*(.25+1.75*s.random());
                p.p=p.p+V{step*(2*s.random()-1.),step*(2*s.random()-1.)};
            } else {
                double rx=s.random(),ry=s.random();
                if (q%9==1) rx=s.pick(2);
                if (q%6==2) ry=s.pick(2);
                p.p=orig.half+V{range.x*rx,range.y*ry};
            }
            offer(p);
        }
        Destination winner=pool[0];
        // Refine the non-smooth objective by short projected gradient steps.
        // A line search handles contact changes without assuming convexity.
        for (auto candidate:pool) {
            if (candidate.cost==INF || winner.cost<=1.e-16) break;
            int iters=candidate.cost<start.cost*1.5 || diversify ? 10 : 5;
            for (int k=0;k<iters && candidate.cost>1.e-16;++k) {
                if (candidate.norm<1.e-12 || candidate.descent.norm2()<1.e-14) break;
                double scale=1.75/candidate.norm;
                bool improved=false;
                for (int attempt=0;attempt<5;++attempt) {
                    Placed q=candidate.block;
                    q.p=q.p+candidate.descent*scale;
                    auto next=evaluate(a,i,q,candidate.cost);
                    if (next.cost+1.e-14<candidate.cost) {
                        candidate=next;
                        improved=true;
                        break;
                    }
                    scale*=.5;
                }
                if (!improved) break;
            }
            if (candidate.cost<winner.cost) winner=candidate;
        }
        if (winner.cost==INF || (!diversify && winner.cost>=start.cost-1.e-14)) return false;
        a[i]=winner.block;
        ++moved;
        return true;
    }

    void separate(Layout& trial,int steps) {
        Energy f(s,trial,limit);
        f.weights=weights.data();
        f.solve(trial,steps);
    }

    Layout run(Layout a,int iterations) {
        best=INF;
        lower=lower_bound(s,a);
        record(a);
        if (saved.empty()) {
            auto trial=reconcile(s,a,4);
            if (trial.empty() || !record(trial)) return {};
        }
        Layout current,backup;
        int stall=0,window=0;
        double best_loss=INF;
        double contraction=s.W*(.006+.035*s.random());
        for (int it=0;it<iterations && !s.expired() && best>lower+EPS;++it) {
            if (current.empty() || window>20) {
                if (window>20) contraction*=.53;
                if (contraction<.0006*s.W) contraction=s.W*(.004+.015*s.random());
                for (int k:penalized) weights[k]=weights[(k%n)*n+k/n]=1.;
                penalized.clear();
                limit=std::max(lower,best-contraction);
                current=saved;
                double x=s.random()*best;
                bool linear=s.pick(2);
                for (int i=0;i<n;++i) if (!s.spec[i].locked) {
                    V& p=current[i].p;
                    if (linear) p.x*=limit/best;
                    else p.x-=std::clamp(p.x-x,0.,best-limit);
                }
                separate(current,130);
                if (extract(current)) {
                    current.clear();
                    contraction=std::min(s.W*.06,contraction*1.1);
                    window=0;
                    continue;
                }
                best_loss=inspect(current);
                backup=current;
                stall=window=0;
            }
            if (active.empty()) {
                current.clear(); contraction*=.75; continue;
            }
            ++window;
            double power=.25+.5*s.random();
            for (int i:active)
                priority[i]=stress[i]*s.random()/std::pow(std::max(1.,area(current,i)),power);
            int count=std::min<int>(int(active.size()),10+s.pick(10));
            std::partial_sort(active.begin(),active.begin()+count,active.end(),
                              [&](int x,int y){return priority[x]>priority[y];});
            if (stall>0 && stall%5==0) {
                int i=active.front();
                if (s.pick(2)) exchange(current,i);
                else search_one(current,i,110,true);
            }
            for (int k=0;k<count && !s.expired();++k)
                search_one(current,active[k],k<3?86:25);
            separate(current,stall%4 ? 42 : 85);
            double raw=inspect(current);
            if ((raw<=best_loss*1.01 || stall%4==0) && extract(current)) {
                current.clear();
                contraction=std::min(s.W*.06,contraction*1.06);
                window=0;
                continue;
            }
            ++stall;
            if (raw<best_loss) {
                if (raw<best_loss*.974) stall=0;
                backup=current;
                best_loss=raw;
            } else if (raw>best_loss*2.+.005 || stall>10) {
                current=backup;
                inspect(current,false);
                if (stall>10) window=30;
            }
        }
        return saved;
    }
};
} // namespace iu
