// Stable redundancy oracle for intersections of unit-normal halfplanes.
// The working polygon is an outer approximation only for pruning. Every
// returned plane retains the original (strictly unrelaxed) RHS in the LP.
#include <algorithm>
#include <cmath>
#include <vector>
namespace {
struct Row { double i,j,nx,ny,rhs,u,v; };
static_assert(sizeof(Row)==7*sizeof(double));
struct P {
    double x,y;
    P operator+(P b) const { return {x+b.x,y+b.y}; }
    P operator-(P b) const { return {x-b.x,y-b.y}; }
    P operator*(double a) const { return {a*x,a*y}; }
};
struct Plane {
    Row r;
    double gap;
    double at(P d) const { return r.nx*d.x+r.ny*d.y+gap; }
};
using std::vector;
struct Reducer {
    vector<Plane> planes;
    vector<P> p,tmp;
    int filter(Row* out,const Row* begin,const Row* end,P delta,double d) {
        if (end-begin==1){*out=*begin; return 1;}
        planes.clear();
        double pad=1.e-7;
        for(auto t=begin;t<end;++t) {
            double g=t->nx*delta.x+t->ny*delta.y-t->rhs;
            pad=std::max(pad,1.e-7-g);
            planes.push_back({*t,g});
        }
        std::sort(planes.begin(),planes.end(),[](const Plane& a,const Plane& b){
            return a.gap<b.gap;
        });
        const double R=d+2*pad;
        p={{-R,-R},{R,-R},{R,R},{-R,R}};
        for(auto& r:planes) {
            P last=p.back();
            double u=r.at(last)+pad;
            tmp.clear();
            for(P s:p) {
                const double v=r.at(s)+pad;
                if((u<0)!=(v<0))tmp.push_back(last+(s-last)*(u/(u-v)));
                if(v>=0)tmp.push_back(s);
                u=v;
                last=s;
            }
            p.swap(tmp);
            if (p.size()<3) {
                // Numerical collapse cannot be used to discard any constraint.
                int m=0;
                for(auto& q:planes)out[m++]=q.r;
                return m;
            }
        }
        int m=0;
        for(auto& q:planes) {
            bool needed=false;
            for(P s:p)if(q.at(s)<=1.e-8){needed=true;break;}
            if(!needed)continue;
            bool duplicate=false;
            for(int j=0;j<m;++j) {
                // Sorted by slack, so the stricter of identical normals stays.
                if(q.r.nx==out[j].nx && q.r.ny==out[j].ny &&
                   q.r.rhs<=out[j].rhs) {duplicate=true;break;}
            }
            if (!duplicate)out[m++]=q.r;
        }
        return m;
    }
};
}
extern "C" int dense_filter(int n, Row* a,const double* x,double radius) noexcept {
    try {
        Reducer r;
        int k=0;
        for(int l=0;l<n;) {
            int i=int(a[l].i),j=int(a[l].j),h=l+1;
            P d{x[2*j]-x[2*i],x[2*j+1]-x[2*i+1]};
            while(h<n && a[h].i==i && a[h].j==j)++h;
            k+=r.filter(a+k,a+l,a+h,d,2.*radius);
            l=h;
        }
        return k;
    }catch(...){return -1;}
}

