// Convex forbidden cells and conservative local feasible intersections.
// Translation is always at the bottom left of the axis-aligned bounding box.
// No cardinal rays or filling of non-monotone cavities is needed.
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <memory>
#include <stdexcept>
#include <unordered_map>
#include <vector>

namespace {
using std::vector;
constexpr double INF = std::numeric_limits<double>::infinity();
struct V {
    double x, y;
    V operator+(V b) const { return {x+b.x,y+b.y}; }
    V operator-(V b) const { return {x-b.x,y-b.y}; }
    V operator*(double a) const { return {a*x,a*y}; }
    double dot(V b) const { return x*b.x+y*b.y; }
    double det(V b) const { return x*b.y-y*b.x; }
    double l1() const { return std::abs(x)+std::abs(y); }
    bool operator==(V b) const { return x==b.x && y==b.y; }
};
using Ring = vector<V>;
struct AABB {
    V l{INF,INF}, r{-INF,-INF};
    void add(V p) {
        l={std::min(p.x,l.x),std::min(p.y,l.y)};
        r={std::max(p.x,r.x),std::max(p.y,r.y)};
    }
    bool clear(const AABB& b,V t,double d) const {
        return t.x>r.x-b.l.x+d || t.x<l.x-b.r.x-d ||
               t.y>r.y-b.l.y+d || t.y<l.y-b.r.y-d;
    }
};
// Merge only along a whole common edge. The two new angles must be convex.
// Keeping collinear vertices lets a later adjacent triangle join a long face.
bool join(Ring& a,const Ring& b) {
    const int m=int(a.size()), n=int(b.size());
    for (int i=0;i<m;++i) for (int j=0;j<n;++j) {
        V u=a[i],v=a[(i+1)%m];
        if (!(v==b[j] && u==b[(j+1)%n])) continue;
        if ((u-a[(i+m-1)%m]).det(b[(j+2)%n]-u)<0 ||
            (v-b[(j+n-1)%n]).det(a[(i+2)%m]-v)<0) return false;
        Ring c; c.reserve(m+n-2);
        for (int k=1;k<m+1;++k) c.push_back(a[(i+k)%m]);
        for (int k=2;k<n;++k) c.push_back(b[(j+k)%n]);
        a.swap(c);
        return true;
    }
    return false;
}
struct Part {
    Ring v;
    AABB box;
    vector<V> normals;
    explicit Part(Ring p): v(std::move(p)) {
        V prev=v.back();
        for (V s:v) {
            box.add(s);
            V a=s-prev;
            double norm=std::hypot(a.x,a.y);
            if (!(norm>0)) throw std::runtime_error("coincident vertices");
            normals.push_back({a.y/norm,-a.x/norm});
            prev=s;
        }
    }
    double support(V n) const {
        double bound=-INF;
        for (V s:v) bound=std::max(bound,n.dot(s));
        return bound;
    }
};
struct Shape {
    AABB box;
    vector<Part> parts;
    Shape(V size,vector<Ring> triangles,bool turn) {
        box.add({0,0}); box.add(size);
        for (Ring& p:triangles) {
            if ((p[1]-p[0]).det(p[2]-p[0])<0) std::reverse(p.begin(),p.end());
            if (turn) for (V& s:p) s=size-s;
        }
        // Restarting an affected pair is sufficient, but the whole list is tiny.
        bool changed=true;
        while (changed) {
            changed=false;
            for (int i=0;i<int(triangles.size());++i)
                for (int j=i+1;j<int(triangles.size());) {
                    if (!join(triangles[i],triangles[j])) { ++j; continue; }
                    triangles.erase(triangles.begin()+j);
                    changed=true;
                }
        }
        for (auto& p:triangles) parts.emplace_back(std::move(p));
    }
};
struct Face {
    V n;
    double rhs;
    double slack(V d) const { return n.dot(d)-rhs; }
};
// A convex Minkowski difference has outward normals from A and -B.
// Each offset is evaluated once, then shared by all copies of those shapes.
using Cell=vector<Face>;
struct Hulls {
    vector<Cell> cells;
    int stride;
    Hulls(const Shape& a,const Shape& b):cells(a.parts.size()*b.parts.size()),stride(int(b.parts.size())){}
    const Cell& get(int u,int v,const Part& a,const Part& b) {
        Cell& c=cells[u*stride+v];
        if (c.empty()) {
            c.reserve(a.normals.size()+b.normals.size());
            for (V n:a.normals) c.push_back({n,a.support(n)+b.support(n*(-1.))});
            for (V n:b.normals) c.push_back({n*(-1.),a.support(n*(-1.))+b.support(n)});
        }
        return c;
    }
};
struct Plane { int u,v; Face f; double gap; };
struct Row { double i,j,nx,ny,k,u,v; };
static_assert(sizeof(Row)==sizeof(double)*7);
struct Catalogue {
    vector<Shape> shapes;
    std::unordered_map<std::uint64_t,std::unique_ptr<Hulls>> cache;
    vector<Plane> candidates,kept;
    vector<Row> rows;
    Ring poly,tmp;
    std::array<double,9> counters{};
    Hulls& hulls(int a,int b) {
        auto& ptr=cache[(std::uint64_t(a)<<32)|std::uint32_t(b)];
        if (!ptr) ptr=std::make_unique<Hulls>(shapes[a],shapes[b]);
        return *ptr;
    }
    void row(int i,int j,const Plane& p) {
        rows.push_back({double(i),double(j),p.f.n.x,p.f.n.y,p.f.rhs,double(p.u),double(p.v)});
    }
    // Intersect in relative displacement space around the current anchor.
    // A redundant plane is dropped only if implied throughout the trust region.
    void reduce(int i,int j,double radius) {
        if (candidates.size()<2) { if (!candidates.empty()) row(i,j,candidates[0]); return; }
        std::sort(candidates.begin(),candidates.end(),[](const Plane& a,const Plane& b){
            return a.gap<b.gap;
        });
        poly={{-radius,-radius},{radius,-radius},{radius,radius},{-radius,radius}};
        kept.clear();
        for (auto& p:candidates) {
            tmp.clear();
            const V n=p.f.n;
            V old=poly.back();
            double x=n.dot(old)+p.gap;
            bool cut=false;
            for (V at:poly) {
                double y=n.dot(at)+p.gap;
                if ((x<0)!=(y<0)) tmp.push_back(old+(at-old)*(x/(x-y)));
                if (y>=0) tmp.push_back(at);
                else if (y< -1.e-9) cut=true;
                old=at; x=y;
            }
            if (!cut) continue;
            if (tmp.empty()) {
                // Infeasible local cell, e.g. an overlapping warm start.
                for (auto& q:candidates) row(i,j,q);
                return;
            }
            kept.push_back(p);
            poly.swap(tmp);
        }
        for (auto& p:kept) {
            bool touching=false;
            for (V v:poly) if (v.dot(p.f.n)+p.gap<=1.e-8) { touching=true; break; }
            if (touching) row(i,j,p);
        }
    }
    // Returns the least separating margin, clamped above by zero.
    double assemble(int n,const int* ids,const double* x,double radius,bool check,bool raw) {
        double margin=0;
        counters.fill(0);
        if (!check) rows.clear();
        for (int i=0;i<n;++i) {
            auto& a=shapes.at(ids[i]);
            V pos{x[2*i],x[2*i+1]};
            for (int j=i+1;j<n;++j) {
                auto& b=shapes.at(ids[j]);
                V t=V{x[2*j],x[2*j+1]}-pos;
                if (a.box.clear(b.box,t,radius)) continue;
                ++counters[0];
                auto& h=hulls(ids[i],ids[j]);
                candidates.clear();
                for (int u=0;u<int(a.parts.size());++u) {
                    auto& p=a.parts[u];
                    if (p.box.clear(b.box,t,radius)) continue;
                    for (int v=0;v<int(b.parts.size());++v) {
                        auto& q=b.parts[v];
                        if (p.box.clear(q.box,t,radius)) continue;
                        ++counters[1];
                        const Cell& c=h.get(u,v,p,q);
                        double best=-INF;
                        int k=-1;
                        for (int f=0;f<int(c.size());++f) {
                            double val=c[f].slack(t);
                            if (val>=radius*c[f].n.l1()) {k=-1; break;}
                            if (val>best) { k=f; best=val; }
                        }
                        if (k==-1) continue;
                        margin=std::min(margin,best);
                        if (!check) candidates.push_back({u,v,c[k],best});
                    }
                }
                if (check || candidates.empty()) continue;
                counters[2]+=double(candidates.size());
                if (raw) for (auto& p:candidates) row(i,j,p);
                else reduce(i,j,radius);
            }
        }
        counters[3]=double(rows.size()); counters[4]=double(cache.size()); counters[5]=margin;
        return margin;
    }
    void artificial(const int* ids,const double* x,int m,const Row* active,double* res) {
        for (int k=0;k<m;++k) {
            const Row& r=active[k];
            int i=int(r.i),j=int(r.j),u=int(r.u),v=int(r.v);
            const Cell& c=hulls(ids[i],ids[j]).get(u,v,shapes[ids[i]].parts[u],shapes[ids[j]].parts[v]);
            V t{x[2*j]-x[2*i],x[2*j+1]-x[2*i+1]};
            double best=-INF;
            for (const Face& f:c) best=std::max(best,f.slack(t));
            res[k]=best;
        }
    }
};
} // namespace

extern "C" {
void* geom_create() noexcept { try { return new Catalogue(); } catch (...) { return nullptr; } }
void geom_free(Catalogue* g) noexcept { delete g; }
int geom_add(Catalogue* g,double w,double h,int n,const double* pts) noexcept {
    try {
        vector<Ring> pieces(n,Ring(3));
        for (auto& t:pieces) for (auto& v:t) { v={pts[0],pts[1]};pts+=2; }
        g->shapes.emplace_back(V{w,h},pieces,false);
        g->shapes.emplace_back(V{w,h},pieces,true);
        return int(g->shapes.back().parts.size());
    } catch (...) { return -1; }
}
int geom_planes(Catalogue* g,int n,const int* ids,const double* x,double movement,int raw,
                const Row** rows,double* meta) noexcept {
    try {
        g->assemble(n,ids,x,2*movement,false,raw!=0);
        *rows=g->rows.data();
        std::copy(g->counters.begin(),g->counters.end(),meta);
        return int(g->rows.size());
    } catch (...) { return -1; }
}
double geom_margin(Catalogue* g,int n,const int* ids,const double* x) noexcept {
    try { return g->assemble(n,ids,x,0.,true,false); } catch (...) { return -INF; }
}
int geom_active(Catalogue* g,const int* ids,const double* x,int m,const Row* rows,double* out) noexcept {
    try { g->artificial(ids,x,m,rows,out);return 0; } catch (...) { return -1; }
}
}

