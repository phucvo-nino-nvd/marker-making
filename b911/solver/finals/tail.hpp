#pragma once
// Empty the right end of a strip by moving a part into a free pocket, or by
// evicting a small set of movable pieces and inserting them in turn.
// Infeasible working states never escape the constructor.
#include "relax.hpp"

namespace iu {
struct Ejection {
    struct Endpoint {
        double x;
        int code;
        bool operator<(const Endpoint &b) const {
            return x<b.x || (x==b.x && code<b.code);
        }
    };
    struct Barrier {
        double x,y,hh;
        int id;
        Band band;
    };
    struct Candidate {
        Placed part;
        double cost=INF;
        int k=0;
        std::array<int,4> blockers{};
    };
    Search &s;
    int n;
    vector<double> area;
    vector<int> pending,tabu,moved,active,where;
    vector<char> absent;
    vector<Endpoint> events;
    vector<Barrier> barriers;
    vector<double> heights;
    double lower,best,goal;
    Layout saved;
    Ejection(Search &search):s(search),n(s.n),area(n),tabu(n),moved(n),where(n),absent(n) {
        for(int i=0;i<n;i++)area[i]=s.table.shapes[0][s.input[i].id].area;
        pending.reserve(n);active.reserve(n);events.reserve(2*n+2);
        barriers.reserve(n);heights.reserve(3*n);
    }

    // For a fixed ordinate, every obstacle forbids an open interval on x.
    // Crossing an endpoint changes the eviction set, so inspect every one.
    Candidate relocate(const Layout &a,int moving,int step,int level,int max_count,double temp) {
        Candidate answer;
        const auto item=a[moving];
        V h=item.half;
        double minY=h.y,maxY=s.W-h.y,minX=h.x,maxX=goal-h.x;
        if(maxX<minX || maxY<minY)return answer;
        double stride=(maxY-minY)/std::max(1,level);
        double bias=s.random();
        double scale=std::max(1.,area[moving]);
        double dir=s.pick(4)==0?-1.:1.;
        heights.clear();
        heights.push_back(minY); heights.push_back(maxY);
        for(int i=0;i<level;i++)heights.push_back(minY+stride*(i+bias));
        for(int j=0;j<n;j++)if(!absent[j]){
            auto b=a[j];
            double r=b.p.y+b.half.y+h.y,l=b.p.y-b.half.y-h.y;
            if(l>minY && l<maxY)heights.push_back(l);
            if(r>minY && r<maxY)heights.push_back(r);
        }
        if((int)heights.size()>level+2) {
            std::shuffle(heights.begin()+level+2,heights.end(),s.rng);
            if(int(heights.size())>level*2+2)heights.resize(level*2+2);
        }
        bool turn=s.spec[moving].turn<0&&s.spec[moving].group<0;
        for(int f=0;f<=int(turn);f++) {
            int shape=item.id^f;
            barriers.clear();
            for(int j=0;j<n;j++)if(!absent[j]) {
                auto &b=a[j];
                barriers.push_back({b.p.x,b.p.y,b.half.y+h.y,j,s.table.get(b.id,shape)});
            }
            for(double y:heights) {
                if(s.expired())return answer;
                ++s.probes;
                events.clear();
                events.push_back({minX,0});events.push_back({maxX,0});
                for(const auto &b:barriers) {
                    double dy=y-b.y;
                    if(std::abs(dy)>=b.hh-1e-10)continue;
                    double l=b.x+b.band.lo(dy),r=b.x+b.band.hi(dy);
                    ++s.pairs;
                    if(r<=minX+1e-10||l>=maxX-1e-10||r<=l)continue;
                    events.push_back({l,b.id+1});
                    events.push_back({r,-b.id-1});
                }
                std::sort(events.begin(),events.end());
                active.clear();
                // Leave before entering at equal x, so touching is allowed.
                auto probe=[&](double x) {
                    if(x<minX||x>maxX||int(active.size())>max_count)return;
                    if(!active.empty() && answer.k==0 && std::isfinite(answer.cost))return;
                    double cost=0.;
                    for(int j:active) {
                        if(s.spec[j].locked || tabu[j]>step || moved[j]>=4)return;
                        cost+=.14+area[j]/scale*(1.+.4*moved[j]);
                    }
                    if(cost>1.1+temp*1.5)return;
                    cost*=1.+temp*(s.random()-.5);
                    cost+=dir*.028*x/goal+.018*s.random();
                    if(cost>=answer.cost)return;
                    answer.cost=cost;
                    answer.part={{x,y},h,shape};
                    answer.k=int(active.size());
                    std::copy(active.begin(),active.end(),answer.blockers.begin());
                };
                size_t i=0;
                while(i<events.size()) {
                    double x=events[i].x;
                    while(i<events.size()&&events[i].x==x&&events[i].code<0) {
                        int j=-events[i++].code-1;
                        int p=where[j];
                        active[p]=active.back();
                        where[active[p]]=p;
                        active.pop_back();
                    }
                    probe(x);
                    while(i<events.size()&&events[i].x==x) {
                        int j=events[i++].code-1;
                        if(j<0)continue;
                        where[j]=int(active.size());
                        active.push_back(j);
                    }
                }
            }
        }
        return answer;
    }
    bool record(const Layout &a) {
        double L=Search::length(a);
        if(L>=best-1e-7||!s.feasible(a))return false;
        best=L;saved=a;
        return true;
    }

    bool patch(int level) {
        Layout a=saved;
        pending.clear();
        std::fill(absent.begin(),absent.end(),0);
        std::fill(tabu.begin(),tabu.end(),0);
        std::fill(moved.begin(),moved.end(),0);
        auto remove=[&](int j){
            if(!absent[j]) { pending.push_back(j);absent[j]=true; }
        };
        for(int i=0;i<n;i++)if(a[i].end()>goal+EPS) {
            if(s.spec[i].locked)return false;
            remove(i);
        }
        if(pending.empty())return false;
        int budget=std::min(70,12+7*int(pending.size()));
        int width=1+s.pick(3);
        double temp=.28+.67*s.random();
        int protect=2+s.pick(4);
        for(int step=0;step<budget && !s.expired();step++) {
            // The largest item gets first choice of pockets.
            double top=-1.;
            int idx=0;
            for(int k=0;k<int(pending.size());k++) {
                double q=area[pending[k]]*(.4+1.2*s.random());
                if(q>top){top=q;idx=k;}
            }
            int i=pending[idx];
            Candidate q=relocate(a,i,step,level,width,temp);
            if(!std::isfinite(q.cost))return false;
            pending[idx]=pending.back();pending.pop_back();
            a[i]=q.part;absent[i]=false;tabu[i]=step+protect;moved[i]++;
            for(int k=0;k<q.k;k++)remove(q.blockers[k]);
            if(pending.empty()){
                bool good=record(a);
                if(!s.expired() && compress_axis(s,a))good=record(a)||good;
                return good;
            }
        }
        return false;
    }
    Layout run(int steps) {
        if(n>1100 || n<=1 || !s.warm)return {};
        lower=lower_bound(s,s.input);
        best=INF;
        if(!record(s.input))return {};
        double range=.065;
        int stall=0;
        for(int k=0;k<steps && !s.expired() && best>lower+EPS;k++) {
            double u=s.random();
            double gain=s.W*(.002+range*u*u);
            if(k%7==6)gain*=2.;
            goal=std::max(lower,best-gain);
            if(patch(24+s.pick(34))){
                stall=0;
                range=std::min(.18,range*1.18);
            } else if(++stall>=4) {
                stall=0;
                range=range<.013?.10:range*.54;
            }
        }
        return saved;
    }
};
} // namespace iu

