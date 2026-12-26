#pragma once
#include "relax.hpp"
#include <cstdlib>
#include <cstring>

namespace iu::escape4d {

inline bool enabled() {
    static const bool value=[] {
        const char* e=std::getenv("IU_D_ESCAPE");
        return e && e[0]=='1' && !e[1];
    }();
    return value;
}

enum class Mode { original, gate, large };
inline Mode mode() {
    static const Mode value=[] {
        const char* e=std::getenv("IU_E_ESCAPE");
        if (e && !std::strcmp(e,"gate")) return Mode::gate;
        if (e && !std::strcmp(e,"large")) return Mode::large;
        return Mode::original;
    }();
    return value;
}

// Use exactly the same orientation as Neighborhood::load. A wall-only
// violation or an already touching, non-penetrating neighbour does not count.
inline bool dominant(Search& s,const Layout& a,int i,int j,double stress) {
    if (!(stress>0.)) return false;
    const auto& u=a[std::min(i,j)];
    const auto& v=a[std::max(i,j)];
    V d=v.p-u.p,h=v.half+u.half;
    if (std::abs(d.x)>=h.x || std::abs(d.y)>=h.y) return false;
    Projection pr;
    return pr.inside(s.table.get(u.id,v.id),d) && pr.best>0. && pr.best>=.5*stress;
}

#ifdef IU_D_ESCAPE_TRACE
inline thread_local unsigned pivots=0;
#endif

// Roll two neighbouring pieces around one another. For each vertical offset
// both ends of the no-fit interval give a contact pose. Translate the pair
// together to stay close to its old midpoint, then price external conflicts.
// Never mutate the trial until a complete candidate search has finished.
inline bool pivot(Search& s,Layout& a,int i,double limit,Mode policy=Mode::original,double stress=0.) {
    if (s.spec[i].locked || s.expired()) return false;
    const Placed u=a[i];
    int j=-1;
    double nearest=INF;
    for (int k=0;k<s.n;++k) if (i!=k && !s.spec[k].locked) {
        V d=a[k].p-u.p, h=u.half+a[k].half;
        // Seek a horizontal bottleneck, ignoring already stacked neighbours.
        if (std::abs(d.y)>=h.y-EPS || std::abs(d.x)>1.25*h.x) continue;
        double key=std::abs(d.x)/h.x+std::abs(d.y)/h.y;
        if (key<nearest) {nearest=key;j=k;}
    }
    if (j<0) return false;
    if (policy==Mode::gate && !dominant(s,a,i,j,stress)) return false;
    const Placed v=a[j];
    const V h=u.half+v.half, mid=(u.p+v.p)*.5;
    const double reach=std::min(h.y,s.W-h.y);
    if (reach<=EPS || s.expired()) return false;
    // Large markers: price at most 96 external neighbours per contact.
    // Restrict the trial centres to a window and test the nearest point
    // of that window against each obstacle's expanded box. Never truncate
    // the conflict list: on overflow fall back to the usual move.
    const bool local=policy==Mode::large && s.n>256;
    std::array<int,96> ids;
    int count=0;
    const double left=mid.x-h.x,right=mid.x+h.x;
    if (local) {
        if (s.n>640) return false;
        for (int k=0;k<s.n;++k) if (k!=i && k!=j) {
            const double x=a[k].p.x;
            if (std::abs(std::clamp(x,left,right)-x)>=
                std::max(u.half.x,v.half.x)+a[k].half.x) continue;
            if (count==int(ids.size())) return false;
            ids[count++]=k;
        }
    }
    Band band=s.table.get(u.id,v.id);
    double best=INF;
    V first{},second{};
    for (double step:{-1.,1.,-.7,.7,-.35,.35}) {
        const double dy=reach*step;
        const bool stack=std::abs(dy)>=h.y-EPS;
        for (int side=0;side<(stack?1:2);++side) {
            if (s.expired()) return false;
            const double dx=stack ? 0. : (side ? band.lo(dy) : band.hi(dy));
            // Change contact substantially, even if the old pose scored well.
            if (std::abs(dy-(v.p.y-u.p.y))<.2*reach &&
                std::abs(dx-(v.p.x-u.p.x))<.2*h.x) continue;
            V lo{std::max(u.half.x,v.half.x-dx),std::max(u.half.y,v.half.y-dy)};
            V hi{limit-std::max(u.half.x,v.half.x+dx),s.W-std::max(u.half.y,v.half.y+dy)};
            if (lo.x>hi.x+EPS || lo.y>hi.y+EPS) continue;
            V p{std::clamp(mid.x-.5*dx,lo.x,std::max(lo.x,hi.x)),
                std::clamp(mid.y-.5*dy,lo.y,std::max(lo.y,hi.y))};
            V q=p+V{dx,dy};
            if (local && (p.x<left || p.x>right || q.x<left || q.x>right)) continue;
            // Prefer narrower contacts when penetration costs are comparable.
            double cost=.001*dx*dx+.00001*((p-u.p).norm2()+(q-v.p).norm2());
            for (int t=0;t<(local?count:s.n) && cost<best;++t) {
                if ((t&15)==0 && s.expired()) return false;
                int k=local?ids[t]:t;
                if (k==i || k==j) continue;
                auto price=[&](const Placed& piece,V pos) {
                    V d=pos-a[k].p, r=piece.half+a[k].half;
                    if (std::abs(d.x)>=r.x || std::abs(d.y)>=r.y) return;
                    Projection pr;
                    if (pr.inside(s.table.get(a[k].id,piece.id),d)) cost+=pr.best;
                };
                price(u,p);
                price(v,q);
            }
            if (cost<best) {best=cost;first=p;second=q;}
        }
    }
    if (best==INF || s.expired()) return false;
    a[i].p=first;
    a[j].p=second;
    return true;
}

} // namespace iu::escape4d
