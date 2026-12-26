// Resonance, independent implementation. Idea: TesseraX NFP-Sparrow 3cfb614,
// UIT.CodongCanTinIU (MIT, see ../TesseraX-LICENSE). No upstream code.
// Compiled together with this project's Dean geometry, using its convex cells.
#include "planes.cpp"
#include <queue>
#include <unordered_set>

namespace {
struct Segment {
    V a, b, nearest;
    double d2;
    bool operator<(const Segment& s) const {return d2>s.d2;}
};
struct Block {
    V offset;
    const Cell* c;
    // Cells are shared among copies. Their positions are not.
    int piece;
    bool operator==(const Block& v) const {return c==v.c && piece==v.piece;}
};
struct Hash {
    size_t operator()(const Block& h) const {
        return std::hash<const Cell*>{}(h.c) ^ (size_t(h.piece)*2654435761u);
    }
};

// A query works in coordinates of the moving piece's bounding-box minimum.
// Expand a forbidden cell only when it contains a closest candidate. Keep
// both remainders of the tested segment, including boundary contact points.
struct Project {
    Catalogue& db;
    const int *ids;
    const double *xy;
    int moving, turn;
    V target, lo, hi;
    std::priority_queue<Segment> heap;
    std::unordered_set<Block,Hash> opened;
    vector<int> near;
    int visits=0;
    static constexpr double eps=1.e-8;
    Project(Catalogue& db,int n,const int* ids,const double* xy,int i,int id,V t,V l,V h,int ignore)
      : db(db),ids(ids),xy(xy),moving(i),turn(id),target(t),lo(l),hi(h) {
        const auto& b=db.shapes.at(turn).box;
        for (int j=0;j<n;++j) if (j!=moving && j!=ignore) {
            V p=position(j);
            const auto& a=db.shapes.at(ids[j]).box;
            if (p.x+a.r.x<lo.x || p.y+a.r.y<lo.y || p.x>hi.x+b.r.x || p.y>hi.y+b.r.y) continue;
            near.push_back(j);
        }
    }
    V position(int j) const {return {xy[2*j],xy[2*j+1]};}
    V clamp(V q) const {return {std::clamp(q.x,lo.x,hi.x),std::clamp(q.y,lo.y,hi.y)};}

    // Return one cell strictly containing p. No rasterization, no convex
    // envelope around a concave outline.
    Block blocker(V p) {
        const auto& b=db.shapes[turn];
        for (int j:near) {
            V base=position(j), q=p-base;
            const auto& a=db.shapes[ids[j]];
            if (a.box.clear(b.box,q,0)) continue;
            auto& hulls=db.hulls(ids[j],turn);
            for (int k=0;k<int(a.parts.size());++k) {
                const auto& u=a.parts[k];
                if (u.box.clear(b.box,q,0)) continue;
                for (int l=0;l<int(b.parts.size());++l) {
                    const auto& v=b.parts[l];
                    if (u.box.clear(v.box,q,0)) continue;
                    const Cell& c=hulls.get(k,l,u,v);
                    bool inside=true;
                    for (auto f:c) if (f.slack(q)>=-eps) {inside=false;break;}
                    if (inside) return {base,&c,j};
                }
            }
        }
        return {{0,0},nullptr,-1};
    }
    void push(V a,V b) {
        a=clamp(a); b=clamp(b);
        V d=b-a;
        double dd=d.dot(d);
        V z=a+d*(dd>0 ? std::clamp((target-a).dot(d)/dd,0.,1.) : 0.);
        V u=z-target;
        heap.push({a,b,z,u.dot(u)});
    }
    // Intersect z+t*d with n dot (z+t*d) <= rhs.
    static bool clip(V z,V d,Face f,double& l,double& r) {
        double k=d.dot(f.n),h=-f.slack(z);
        if (std::abs(k)<1.e-14) return h>=-1.e-10;
        if (k>0) r=std::min(r,h/k);
        else l=std::max(l,h/k);
        return l<=r+1.e-10;
    }
    void expose(Block b) {
        if (!opened.insert(b).second) return;
        for (auto face:*b.c) {
            V z=face.n*face.rhs, d{-face.n.y,face.n.x};
            double l=-INF,r=INF;
            bool keep=true;
            for (auto f:*b.c) {
                if (!clip(z,d,f,l,r)) {keep=false;break;}
            }
            z=z+b.offset;
            if (keep && clip(z,d,{{-1,0},-lo.x},l,r) && clip(z,d,{{1,0},hi.x},l,r)
                     && clip(z,d,{{0,-1},-lo.y},l,r) && clip(z,d,{{0,1},hi.y},l,r)) {
                push(z+d*l,z+d*r);
            }
        }
    }
    // 1 = nearest witness, 0 = exhausted, -2 = budget (never certify).
    int solve(V& result,int cap) {
        if (lo.x>hi.x || lo.y>hi.y) return 0;
        V q=clamp(target);
        Block b=blocker(q);
        if (!b.c) {result=q;return 1;}
        expose(b);
        while (!heap.empty()) {
            if (++visits>cap) return -2;
            auto s=heap.top();heap.pop();
            b=blocker(s.nearest);
            if (!b.c) {result=s.nearest;return 1;}
            expose(b);
            V d=s.b-s.a;
            double l=-INF,r=INF;
            for (auto f:*b.c) {
                if (!clip(s.a-b.offset,d,f,l,r)) return -3;
            }
            if (l>=0 && l<1) push(s.a,s.a+d*l);
            if (r<=1 && r>0) push(s.a+d*r,s.b);
        }
        return 0;
    }
};
}

extern "C" int nfp_project(Catalogue* db,int n,const int* ids,const double* xy,
                           int i,int turn,int ignore,int cap,const double* args,double* out) noexcept {
    try {
        Project p(*db,n,ids,xy,i,turn,{args[0],args[1]},{args[2],args[3]},{args[4],args[5]},ignore);
        V v{};
        int code=p.solve(v,cap);
        out[0]=v.x;out[1]=v.y;
        out[2]=p.visits;out[3]=p.opened.size();out[4]=p.near.size();
        return code;
    } catch (...) {return -1;}
}

// Descent for a temporary overlap after an exchange. Each cost term is the
// Euclidean MTV against one fixed neighbour, even in a concavity. A truncated
// geometry query invalidates the trial, never counts as zero penetration.
namespace {
struct Hit {int j; V delta; double depth;};
struct Loss {
    double total=0, energy=0, worst=0;
    V push{}, average{};
    vector<Hit> hits;
};

int relax_one(Catalogue& db,int n,const int* ids,double* xy,int i,double L,double W,
              int rounds,double* stats) {
    V size=db.shapes.at(ids[i]).box.r,upper=V{L,W}-size;
    if (upper.x<0||upper.y<0) return 0;
    auto clamp=[&](V p){return V{std::clamp(p.x,0.,upper.x),std::clamp(p.y,0.,upper.y)};};
    V orig=clamp({xy[2*i],xy[2*i+1]});
    V lo=orig-V{40,40},hi=orig+V{40,40};
    Project window(db,n,ids,xy,i,ids[i],orig,lo,hi,-1);
    vector<double> weight(n,1.);
    auto evaluate=[&](V p,Loss& a) {
        double mass=0;
        for (int j:window.near) {
            V base=window.position(j);
            const auto& shape=db.shapes[ids[j]];
            if (shape.box.clear(db.shapes[ids[i]].box,p-base,0)) continue;
            // Only j participates in this MTV. The rectangle extends beyond
            // the entire forbidden cell so a wall does not distort its depth.
            Project pair(db,0,ids,xy,i,ids[i],p,base-size-V{1,1},base+shape.box.r+V{1,1},-1);
            pair.near.push_back(j);
            V v;
            int rc=pair.solve(v,96);
            stats[0]+=1;
            if (rc!=1) {stats[1]+=1;return false;}
            V u=v-p;
            double d=std::hypot(u.x,u.y);
            if (d<=1.e-8) continue;
            double cost=d*weight[j];
            a.energy+=cost;
            a.total+=d;
            a.average=a.average+u*weight[j];
            mass+=weight[j];
            a.hits.push_back({j,u,d});
            if (cost>a.worst) {a.worst=cost; a.push=u;}
        }
        if (mass>0) a.average=a.average*(1./mass);
        return true;
    };
    V p=orig,best=p;
    double record=INF;
    for (int k=0;k<=rounds;++k) {
        Loss a;
        if (!evaluate(p,a)) return 0;
        if (k==0) stats[2]=a.total;
        if (a.total<record) {best=p;record=a.total;}
        if (a.total<=1.e-8||k==rounds) break;
        // Keep the true lowest unweighted loss while GLS can walk across
        // a higher-cost intermediate state to escape repeated contacts.
        double high=0;
        for (auto h:a.hits) high=std::max(high,h.depth);
        for (int j:window.near) weight[j]=std::max(1.,weight[j]*.87);
        for (auto h:a.hits) weight[h.j]+=h.depth/high;
        V d=(k%3==0 || a.hits.size()==1) ? a.push : a.average*1.45;
        V next=clamp(p+d);
        next={std::clamp(next.x,lo.x,hi.x),std::clamp(next.y,lo.y,hi.y)};
        if ((next-p).l1()<1.e-8 && k%3!=0) break;
        p=next;
    }
    xy[2*i]=best.x;xy[2*i+1]=best.y;
    stats[3]=record;
    return 1;
}
}
extern "C" int nfp_gls(Catalogue* db,int n,const int* ids,double* xy,int i,double L,double W,
                       int rounds,double* stats) noexcept {
    try{return relax_one(*db,n,ids,xy,i,L,W,rounds,stats);}
    catch(...){return -1;}
}
