"""Bytewise comparison of the optional 4C CPU paths against scalar 4A."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


NATIVE = Path(__file__).resolve().parents[1] / "solver/cutting/native"
FIXTURE = r"""
#include "improve.hpp"
#include <cstdio>
using namespace iu;

static void require(bool ok) {
    if (!ok) throw std::runtime_error("fixture invariant");
}
template<class T> static void emit(T x) { std::fwrite(&x,sizeof(x),1,stdout); }
static void point(V v) {
    require(std::isfinite(v.x) && std::isfinite(v.y));
    emit(v.x); emit(v.y);
}
static void around(vector<double>& values,double v) {
    values.push_back(std::nextafter(v,-INF));
    values.push_back(v);
    values.push_back(std::nextafter(v,INF));
}
static void snapshot(Search& s,const Layout& a) {
    emit(a.size());
    for (const auto& v:a) { point(v.p); emit(v.id); }
    emit(s.probes); emit(s.pairs); emit(s.evals); emit(s.table.cache.size());
    auto rng=s.rng;
    for (int i=0;i<8;++i) emit(rng());
}

static void scan(Tables& t) {
    // Reuse the same buffers when the size crosses the fallback threshold.
    const int n=97;
    vector<int> data(4*n),ids;
    vector<double> poses(3*n);
    for (int i=0;i<n;++i) {
        data[4*i]=i%3; data[4*i+1]=i%2; data[4*i+3]=-1;
        poses[3*i]=double(i*7%64);
        poses[3*i+1]=double(i*13%57);
    }
    Search s(t,n,data.data(),poses.data(),223,60.);
    Insertion ins(s);
    const Layout& a=s.input;
    for (int count:{23,24,97,0,47}) for (bool vertical:{false,true}) {
        ids.resize(count);
        std::iota(ids.begin(),ids.end(),0);
        auto left=[&](int i) {
            V v=a[i].p-a[i].half;
            return vertical?v.y:v.x;
        };
        std::sort(ids.begin(),ids.end(),[&](int i,int j){ return left(i)<left(j); });
        const V h=vertical?a[0].half.swapped():a[0].half;
        ins.prepare(a,ids,h,0,vertical);
        vector<double> ys;
        for (int k=-1;k<=9;++k) around(ys,k*8.);
        for (const auto& o:ins.obs) {
            around(ys,o.y+(o.hh-EPS));
            around(ys,o.y-(o.hh-EPS));
        }
        for (double y:ys) {
#if defined(IU_C_SCAN) || defined(IU_C_CPU)
            const auto& row=ins.scanline(y);
            if (count>=24 && y==32.) require(row.size()<ins.obs.size());
#else
            const auto& row=ins.obs;
#endif
            // Compare active obstacle order even after the free_x cutoff.
            for (const auto& o:row) if (std::abs(y-o.y)<o.hh-EPS) {
                emit(o.x); emit(o.y); emit(o.first); emit(o.last);
            }
            emit(INF);
            for (double bound:{3.,15.,55.,INF}) {
#if defined(IU_C_SCAN) || defined(IU_C_CPU)
                emit(ins.free_in(row,h.x,y,bound));
#else
                emit(ins.free_x(h.x,y,bound));
#endif
                emit(s.probes); emit(s.pairs);
            }
        }
    }
    require(s.pairs>0);
}

static void project(Tables& t) {
    std::mt19937_64 rng(317);
    auto rand01=[&](){ return std::generate_canonical<double,52>(rng); };
    for (bool axis:{false,true}) for (int i=0;i<6;++i) for (int j=0;j<6;++j) {
        Band b=t.get(i,j,axis);
        vector<double> ys;
        around(ys,0.);
        for (const auto& s:b.right->segments) { around(ys,s.lo); around(ys,s.hi); }
        for (const auto& s:b.left->segments) { around(ys,-s.lo); around(ys,-s.hi); }
        for (int k=0;k<64;++k) ys.push_back((2.*rand01()-1.)*b.right->half);
        for (double y:ys) {
            const double lo=b.lo(y),hi=b.hi(y);
            vector<double> xs{0.,(lo+hi)*.5,lo+(hi-lo)*rand01()};
            around(xs,lo); around(xs,hi);
            for (double x:xs) {
                Projection q;
                bool hit=q.inside(b,{x,y});
                emit(hit); emit(q.best); point(q.d);
                require(!hit || std::isfinite(q.best));
            }
        }
    }
#if defined(IU_C_PROJ) || defined(IU_C_CPU)
    // Rectangles have constant profiles. At a tie the earlier side wins.
    Band b=t.get(0,0);
    require(!b.left->may_improve(-3.,1.));
    require(!b.left->may_improve(0.,16.));
    require(b.left->may_improve(0.,std::nextafter(16.,INF)));
#endif
}

static void wide_profile(Tables& t) {
    // A convex chain with 512 strictly decreasing slopes. Force real bin
    // starts past 255 rather than just querying the last segment of a cell.
    vector<double> chain{0.,0.};
    for (int k=0;k<=512;++k) {
        chain.push_back(2.+k*(512.-k)/2048.);
        chain.push_back(k);
    }
    chain.push_back(0.); chain.push_back(512.);
    Shape a(chain.data(),int(chain.size()/2),false,false);
    Profile p(a,t.shapes[0][0]);
    require(p.segments.size()>256);
    vector<double> ys;
    for (int k=0;k<=Profile::BINS;++k) around(ys,k/p.scale-p.half);
    for (const auto& s:p.segments) around(ys,s.hi);
    bool wide=false;
    for (double y:ys) {
        int cell=std::clamp(int((y+p.half)*p.scale),0,Profile::BINS-1);
        double cut=cell/p.scale-p.half;
        unsigned j=0;
        while (j+1<p.segments.size() && p.segments[j].hi<cut) ++j;
        if (j>255) {
            wide=true;
#ifdef IU_C_PACK
            require(p.first[cell]==255);
#endif
        }
        while (j+1<p.segments.size() && p.segments[j].hi<=y) ++j;
        require(p.index(y)==j);
        emit(p.index(y)); emit(p.x(y));
    }
    require(wide);
#ifdef IU_C_PACK
    if (sizeof(vector<Segment>)==24 && sizeof(size_t)==8)
        require(sizeof(Profile)==128 && alignof(Profile)==64);
#endif
}

static void neighborhoods(Tables& t) {
    const int n=64;
    vector<int> data(4*n);
    vector<double> poses(3*n);
    for (int i=0;i<n;++i) {
        data[4*i]=i%3; data[4*i+1]=i%7==0 ? 0 : -1;
        data[4*i+2]=i%17==0; data[4*i+3]=i==2 || i==3 ? 2 : -1;
        poses[3*i]=double(i/8)*8.;
        poses[3*i+1]=double(i%8)*8.;
    }
    for (int seed:{223,317}) {
        Search s(t,n,data.data(),poses.data(),seed,60.);
        s.deadline=Clock::time_point::max();
        Layout a=s.input;
        require(s.feasible(a));
        Neighborhood nh(s);
        nh.limit=Search::length(a)-1.;
        nh.relocate(a,1,56);
        snapshot(s,a);
        nh.patch(a,4);
        snapshot(s,a);
        require(s.probes>0);
        emit(nh.load(a));
        for (double v:nh.stress) emit(v);
        Energy e(s,a,nh.limit);
        emit(e.solve(a,32));
        Field x(n),g(n);
        for (int i=0;i<n;++i) x[i]=a[i].p;
        emit(e(x,g));
        for (V v:g) point(v);
        snapshot(s,a);
        Search fresh(t,n,data.data(),poses.data(),seed,60.);
        fresh.deadline=Clock::time_point::max();
        Layout best=Neighborhood(fresh).run(fresh.input,12,true);
        require(best.size()==n && fresh.feasible(best) && fresh.evals>0);
        snapshot(fresh,best);
    }
}

int main(int argc,char** argv) {
    require(argc==2);
    Tables t(64.);
    const double box[]={0,0,4,0,4,6,0,6};
    const double notch[]={0,0,6,0,6,2,3,2,3,4,5,4,5,6,0,6};
    const double slope[]={0,0,6,1,4,2,6,3,5,5,1,7};
    t.add(box,4); t.add(notch,8); t.add(slope,6);
    switch (argv[1][0]) {
        case 's': scan(t); break;
        case 'p': project(t); break;
        case 'w': wide_profile(t); break;
        case 'n': neighborhoods(t); break;
        default: return 1;
    }
}
"""


class CpuTest(unittest.TestCase):
    def test_exact_fixed_work(self):
        flags = ["-std=c++17", "-O3", "-DNDEBUG", "-Wall", "-Wextra", "-fPIC", "-pthread"]
        compiler = os.environ.get("CXX", "c++")
        with TemporaryDirectory(prefix="iu-4c-cpu-") as tmp:
            expected = {}
            for arm in ("stock", "IU_C_SCAN", "IU_C_PROJ", "IU_C_CPU", "IU_C_PACK"):
                exe = Path(tmp) / arm
                defines = [] if arm == "stock" else ["-D" + arm]
                if arm == "IU_C_PACK":
                    defines.append("-DIU_C_CPU")
                subprocess.run(
                    [compiler, *flags, *defines, "-I", str(NATIVE), "-x", "c++", "-", "-o", str(exe)],
                    input=FIXTURE, text=True, check=True,
                )
                for case in ("scan", "project", "wide", "neighborhoods"):
                    with self.subTest(case=case, arm=arm):
                        actual = subprocess.check_output([str(exe), case])
                        self.assertTrue(actual)
                        if arm == "stock":
                            expected[case] = actual
                        else:
                            self.assertTrue(actual == expected[case], "Binary state differs from stock")


if __name__ == "__main__":
    unittest.main()
