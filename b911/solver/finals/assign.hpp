#pragma once
#include "relax.hpp"

namespace iu {
// Match physical items to poses. The objective is a local separable
// approximation. Joint separation and exact validation still follow.
struct Reassign {
    static constexpr int cap=9;
    struct Choice { double value; V p; int id; };
    Choice C[cap][cap];
    int ix[cap]{};
    int k=0;
    Search& s;
    double L;
    Reassign(Search& s_,double limit):s(s_),L(limit) {}

    void assign(Layout& a) {
        // Dual labels and shortest augmenting paths in the dense k x k graph.
        int p[cap+1]={},path[cap+1]={};
        double u[cap+1]={},v[cap+1]={};
        for (int i=1;i<=k;i++) {
            bool used[cap+1]={};
            double gap[cap+1];
            std::fill_n(gap,k+1,INF);
            p[0]=i;
            int j=0;
            do {
                used[j]=true;
                int r=p[j],next=0;
                double delta=INF;
                for (int b=1;b<=k;b++) if (!used[b]) {
                    double y=C[r-1][b-1].value-u[r]-v[b];
                    if (y<gap[b]) {gap[b]=y;path[b]=j;}
                    if (gap[b]<delta) {delta=gap[b];next=b;}
                }
                if (!next) return;
                for (int b=0;b<=k;b++) {
                    if (used[b]) {u[p[b]]+=delta;v[b]-=delta;}
                    else gap[b]-=delta;
                }
                j=next;
            } while (p[j]);
            while (j) {int b=path[j];p[j]=p[b];j=b;}
        }
        for (int b=1;b<=k;b++) {
            const auto& q=C[p[b]-1][b-1];
            auto& x=a[ix[p[b]-1]];
            x.p=q.p;
            x.id=q.id;
        }
    }

    Choice score(const Layout& a,int i,int id,V p,const vector<int>& near) {
        Choice ans{INF,p,id};
        V h=a[i].half;
        // A few local translations estimate the cost of moving into a slot.
        for (int pass=0;pass<6;pass++) {
            V g{std::min(0.,p.x-h.x)+std::max(0.,p.x+h.x-L),
                std::min(0.,p.y-h.y)+std::max(0.,p.y+h.y-s.W)};
            double loss=2*g.norm2();
            g=g*2.;
            int active=0;
            for (int j:near) {
                auto& b=a[j];
                V d=p-b.p,r=h+b.half;
                if (std::abs(d.x)>=r.x || std::abs(d.y)>=r.y) continue;
                Projection pr;
                if (pr.inside(s.table.get(b.id,id),d)) {
                    loss+=pr.best;
                    g=g+pr.d;
                    active++;
                }
            }
            if (loss<ans.value) ans={loss,p,id};
            if (g.norm2()<1.e-10) break;
            p=p-g*(1.55/(active+2));
        }
        return ans;
    }

    bool operator()(Layout& a,int center) {
        if (s.spec[center].locked) return false;
        V h=a[center].half;
        double area=s.table.shapes[0][a[center].id].area;
        vector<std::pair<double,int>> close;
        for (int j=0;j<s.n;j++) if (center!=j && !s.spec[j].locked) {
            auto& q=a[j];
            V b=q.half;
            double x=(b.x-h.x)/(b.x+h.x),y=(b.y-h.y)/(b.y+h.y);
            double w=s.table.shapes[0][q.id].area,z=(w-area)/(w+area);
            double dist=x*x+y*y+z*z;
            if (dist<.14) close.emplace_back((dist+.0006)*(.20+s.random()),j);
        }
        std::sort(close.begin(), close.end());
        k=1;
        ix[0]=center;
        int take=std::min(cap,4+s.pick(6));
        bool flexible=s.spec[center].group<0 && s.spec[center].turn<0;
        bool distinct=false;
        for (auto [d,j]:close) {
            if (a[j].id/2==a[center].id/2) continue;
            ix[k++]=j;
            distinct=true;
            if (k>=take) break;
        }
        if (!distinct) return false;
        vector<char> gone(s.n);
        V size={};
        for (int r=0;r<k;r++) {
            int i=ix[r];
            gone[i]=true;
            size.x=std::max(size.x,a[i].half.x);
            size.y=std::max(size.y,a[i].half.y);
        }
        vector<int> near;
        double noise=std::pow(10.,4.*s.random()-3.);
        for (int b=0;b<k;b++) {
            Placed old=a[ix[b]];
            near.clear();
            for (int j=0;j<s.n;j++) if (!gone[j]) {
                V d=old.p-a[j].p,cut=size*1.25+a[j].half;
                if (std::abs(d.x)<cut.x && std::abs(d.y)<cut.y) near.push_back(j);
            }
            for (int r=0;r<k;r++) {
                int i=ix[r];
                bool turn=flexible && s.spec[i].group<0 && s.spec[i].turn<0;
                int id=turn?(a[i].id/2)*2+(old.id&1):a[i].id;
                Choice c=score(a,i,id,old.p,near);
                if (turn && c.value>.01) {
                    auto other=score(a,i,id^1,old.p,near);
                    if (other.value<c.value) c=other;
                }
                c.value=(c.value+noise*s.random())*(.6+.8*s.random());
                if (r==0 && b==0) c.value=1.e16;
                C[r][b]=c;
            }
        }
        assign(a);
        return true;
    }
};
} // namespace iu
