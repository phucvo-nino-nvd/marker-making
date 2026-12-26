#pragma once
#include "relax.hpp"
#include <cstdlib>

namespace iu::escape4d {

inline bool enabled() {
    static const bool value=[] {
        const char* e=std::getenv("IU_D_ESCAPE");
        return e && e[0]=='1' && !e[1];
    }();
    return value;
}

#ifdef IU_D_ESCAPE_TRACE
inline thread_local unsigned pivots=0;
#endif

// Roll two neighbouring pieces around one another. For each vertical offset
// both ends of the no-fit interval give a contact pose. Translate the pair
// together to stay close to its old midpoint, then price external conflicts.
// Never mutate the trial until a complete candidate search has finished.
inline bool pivot(Search& s,Layout& a,int i,double limit) {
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
    const Placed v=a[j];
    const V h=u.half+v.half, mid=(u.p+v.p)*.5;
    const double reach=std::min(h.y,s.W-h.y);
    if (reach<=EPS || s.expired()) return false;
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
            // Prefer narrower contacts when penetration costs are comparable.
            double cost=.001*dx*dx+.00001*((p-u.p).norm2()+(q-v.p).norm2());
            for (int k=0;k<s.n && cost<best;++k) {
                if ((k&15)==0 && s.expired()) return false;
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
