"""Check gate and local pricing separately from benchmark quality."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from order_profile.native_replay import SRC

FIXTURE = r"""
#include "improve.hpp"
using namespace iu;
using escape4d::Mode;
static void check(bool ok) {
    if (!ok) throw std::runtime_error("4E pivot fixture");
}

static bool same(const Layout& a,const Layout& b) {
    for (size_t i=0;i<a.size();++i)
        if (a[i].id!=b[i].id || a[i].p.x!=b[i].p.x || a[i].p.y!=b[i].p.y) return false;
    return true;
}

static void gate(Tables& t) {
    int data[]={0,-1,0,0, 0,-1,0,0, 0,0,1,-1};
    double poses[]={0,0,0, 5,0,0, 13,0,0};
    Search s(t,3,data,poses,1,30.);
    auto a=s.input;
    auto random=s.rng;
    Neighborhood nh(s);
    nh.limit=20.;
    const double cost=nh.load(a);
    check(cost>0. && nh.stress[0]==cost && nh.stress[1]==cost);
    for (int i:{0,1}) {
        auto trial=a;
        check(!escape4d::pivot(s,trial,i,20.,Mode::gate,0.));
        check(!escape4d::pivot(s,trial,i,20.,Mode::gate,std::nextafter(2*cost,INF)));
        check(same(trial,a));
        check(escape4d::pivot(s,trial,i,20.,Mode::gate,2*cost));
        check(s.feasible(trial));
    }
    a[1].p.x+=1.;
    auto trial=a;
    check(!escape4d::pivot(s,trial,0,20.,Mode::gate,cost));
    check(same(trial,a) && random==s.rng);
}

static void large(Tables& t,int n) {
    vector<int> data(4*n);
    vector<double> poses(3*n);
    for (int k=0;k<n;++k) {
        data[4*k+2]=k>=2;
        data[4*k+3]=-1;
        poses[3*k]=6.*k;
    }
    Search s(t,n,data.data(),poses.data(),13,30.);
    auto trial=s.input;
    auto random=s.rng;
    auto ok=escape4d::pivot(s,trial,0,6.*n,Mode::large);
    check(ok==(n<=640));
    if (ok) {
        auto full=s.input;
        check(escape4d::pivot(s,full,0,6.*n));
        check(same(trial,full) && s.feasible(trial));
    } else check(same(trial,s.input));
    if (n==257) {
        // More than the 96-neighbour bound. The exploratory state may
        // overlap, but skipping this pivot must never move either piece.
        auto dense=s.input;
        for (int k=2;k<n;++k) dense[k].p.x=6.;
        auto original=dense;
        check(!escape4d::pivot(s,dense,0,6.*n,Mode::large));
        check(same(dense,original));
        s.deadline=Clock::now();
        check(!escape4d::pivot(s,dense,0,6.*n,Mode::large));
        check(same(dense,original));
    }
    check(random==s.rng);
}

int main(int argc,char** argv) {
    check(argc==3);
    check(escape4d::enabled()==(argv[1][0]=='1'));
    check(int(escape4d::mode())==argv[2][0]-'0');
    Tables t(10.);
    double shape[]={0,0, 6,0, 6,4, 0,4};
    t.add(shape,4);
    gate(t);
    for (int n:{256,257,640,641}) large(t,n);
}
"""


class TestEscape(unittest.TestCase):
    def test_rules(self):
        with TemporaryDirectory() as tmp:
            exe = Path(tmp)/"escape"
            subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-O2", "-DIU_C_CPU",
                            "-I", str(SRC), "-x", "c++", "-", "-o", str(exe)],
                           input=FIXTURE, text=True, check=True)
            for enabled, value, mode in [("1", "", "0"), ("1", "gate", "1"),
                                         ("1", "large", "2"), ("0", "large", "2"),
                                         ("1", "large1", "0")]:
                with self.subTest(enabled=enabled, value=value):
                    subprocess.run([exe, enabled, mode], check=True,
                                   env=dict(os.environ, IU_E_ESCAPE=value, IU_D_ESCAPE=enabled))


if __name__ == "__main__":
    unittest.main()
