#pragma once
#include "relax.hpp"

namespace iu {
namespace chain4 {

// If i precedes j, their centres satisfy x[j] >= x[i] + gap(i,j).
// Vertical separation removes the arc. A fixed linear extension makes the
// network acyclic even for negative distances from deeply nested contours.
struct Network {
    Search& s;
    const int n;
    Layout a;
    vector<int> order;
    vector<double> gaps, head, tail;

    explicit Network(Search& search) : s(search), n(s.n), a(s.input),
        gaps(n*n, -INF), head(n), tail(n) {}

    double& gap(int i, int j) { return gaps[i*n+j]; }

    // Use the sides realized by the input, even when centre order is reversed.
    // A contact cycle is not a valid input to this particular neighbourhood.
    bool start(const Layout& seed) {
        a=seed;
        order.clear();
        vector<vector<int>> out(n);
        vector<int> degree(n);
        for (int i=0;i<n;++i) {
            for (int j=0;j<i;++j) {
                if (s.expired()) return false;
                const V d=a[j].p-a[i].p;
                if (std::abs(d.y)>=a[i].half.y+a[j].half.y-EPS) {
                    gap(i,j)=gap(j,i)=-INF;
                    continue;
                }
                Band f=s.table.get(a[i].id,a[j].id);
                gap(i,j)=f.hi(d.y);
                gap(j,i)=-f.lo(d.y);
                bool forward=gap(i,j)-d.x<=gap(j,i)+d.x;
                int u=forward?i:j, v=forward?j:i;
                out[u].push_back(v);
                ++degree[v];
            }
        }
        while (int(order.size())<n) {
            int k=-1;
            for (int i=0;i<n;++i)
                if (!degree[i] && (k<0 || a[i].p.x<a[k].p.x)) k=i;
            if (k<0) return false;
            order.push_back(k);
            degree[k]=-1;
            for (int j:out[k]) --degree[j];
        }
        return true;
    }

    // Distances from the left wall to each centre and back from the right.
    // Called both with the full order and with a pivot temporarily omitted.
    double paths() {
        double length=0;
        const int m=int(order.size());
        for (int k=0;k<m;++k) {
            int i=order[k];
            double h=a[i].half.x;
            for (int r=0;r<k;++r) {
                int j=order[r];
                h=std::max(h,head[j]+gap(j,i));
            }
            head[i]=h;
            length=std::max(length,h+a[i].half.x);
        }
        for (int k=m-1;k>=0;--k) {
            int i=order[k];
            double t=a[i].half.x;
            for (int r=k+1;r<m;++r) {
                int j=order[r];
                t=std::max(t,gap(i,j)+tail[j]);
            }
            tail[i]=t;
        }
        return length;
    }

    double realize() {
        double length=paths();
        // Both extreme assignments satisfy all arcs. Their mean avoids
        // forcing slack into one end of the strip before continuous polish.
        for (int i:order) a[i].p.x=.5*(head[i]+length-tail[i]);
        return length;
    }

    // For a chosen ordinate and turn, evaluate every cut in O(n). All paths
    // avoiding i are unchanged. The longest one through i is the sum of
    // the best arriving prefix and departing suffix at that cut.
    bool move(int i, double ceiling, bool kick) {
        auto it=std::find(order.begin(),order.end(),i);
        const int original=int(it-order.begin());
        const Placed b=a[i];
        const double h=b.half.x, v=b.half.y;
        const int m=n-1;
        double best=kick?ceiling:head[i]+tail[i];
        order.erase(it);
        paths();
        int slot=original, chosen=b.id;
        double ybest=b.p.y;
        vector<double> incoming(n), suffix(n);
        vector<Band> bands(n);
        bool found=false;
        const bool turn=s.spec[i].turn<0 && s.spec[i].group<0;
        for (int flip=0;flip<=int(turn) && !s.expired();++flip) {
            const int id=b.id^flip;
            for (int j:order) {
                if (s.expired()) break;
                bands[j]=s.table.get(a[j].id,id);
            }
            if (s.expired()) break;
            auto probe=[&](double y) {
                if (y<v-EPS || y>s.W-v+EPS) return;
                ++s.probes;
                suffix[m]=h;
                for (int k=m-1;k>=0;--k) {
                    int j=order[k];
                    double dy=y-a[j].p.y;
                    if (std::abs(dy)>=v+a[j].half.y-EPS) {
                        incoming[j]=-INF;
                        suffix[k]=suffix[k+1];
                    } else {
                        ++s.pairs;
                        incoming[j]=bands[j].hi(dy);
                        suffix[k]=std::max(suffix[k+1],tail[j]-bands[j].lo(dy));
                    }
                }
                double left=h;
                for (int k=0;k<=m;++k) {
                    double span=left+suffix[k];
                    if (span<best-1e-7 && (!kick || flip || std::abs(y-b.p.y)>.015*s.W
                            || std::abs(left-b.p.x)>.04*s.W)) {
                        best=span;
                        chosen=id;
                        slot=k;
                        ybest=y;
                        found=true;
                    }
                    if (k==m || left+h>=best-1e-7) break;
                    int j=order[k];
                    left=std::max(left,head[j]+incoming[j]);
                }
            };
            probe(b.p.y);
            probe(v);
            probe(s.W-v);
            for (int j:order) {
                if (s.expired()) break;
                double span=v+a[j].half.y;
                probe(a[j].p.y-span);
                probe(a[j].p.y+span);
            }
            const double step=(s.W-2*v)/48;
            double phase=s.random();
            for (int k=0;k<48 && !s.expired();++k) probe(v+(k+phase)*step);
            if (chosen==id) {
                for (double d=step*.5;d>.005 && !s.expired();d*=.5) {
                    double y=ybest;
                    probe(y-d);
                    probe(y+d);
                }
            }
        }
        if (found) {
            a[i].id=chosen;
            a[i].p.y=ybest;
            for (int j:order) {
                double dy=ybest-a[j].p.y;
                if (std::abs(dy)>=v+a[j].half.y-EPS) {
                    gap(j,i)=gap(i,j)=-INF;
                } else {
                    Band f=s.table.get(a[j].id,chosen);
                    gap(j,i)=f.hi(dy);
                    gap(i,j)=-f.lo(dy);
                }
            }
        }
        order.insert(order.begin()+slot,i);
        realize();
        return found;
    }
};
} // namespace chain4

inline Layout compact4(Search& s,int levels) {
    if (!s.warm || s.n<2 || s.n>256 || s.expired()) return {};
    for (const auto& it:s.spec) if (it.locked) return {};
    double best=Search::length(s.input);
    const double floor=lower_bound(s,s.input);
    Layout saved;
    chain4::Network g(s);
    auto record=[&](const Layout& trial) {
        double length=Search::length(trial);
        if (length<best-1e-7 && s.feasible(trial)) {
            best=length;
            saved=trial;
        }
    };
    if (!g.start(s.input)) return {};
    g.realize();
    record(g.a);
    for (int pass=0;pass<levels && !s.expired() && best>floor+EPS;++pass) {
        auto ids=g.order;
        std::shuffle(ids.begin(),ids.end(),s.rng);
        std::stable_sort(ids.begin(),ids.end(),[&](int i,int j) {
            return g.head[i]+g.tail[i]>g.head[j]+g.tail[j];
        });
        bool changed=false;
        const double before=best;
        for (int i:ids) {
            if (s.expired() || best<=floor+EPS) break;
            if (g.move(i,best,false)) {
                changed=true;
                record(g.a);
            }
        }
        if (s.expired() || best<=floor+EPS) break;
        if (changed) {
            Layout trial=polish(s,g.a,4);
            if (!trial.empty()) record(trial);
        }
        if (s.expired() || best<=floor+EPS) break;
        if (best<before-1e-7 || pass%3==2) {
            if (!g.start(saved.empty()?s.input:saved)) break;
            g.realize();
        }
        if (best>=before-1e-7 && pass+1<levels) {
            // Cross a plateau with one bounded displacement on a long path.
            // Only strict feasible improvements can replace the saved layout.
            int i=ids[s.pick(std::min(6,s.n))];
            if (g.move(i,best+s.W*(.002+.010*s.random()),true)) record(g.a);
        }
    }
    return saved;
}
} // namespace iu
