"""Fixed-iteration fixture for style 14. Each switch setting gets a fresh process."""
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

static void check(bool ok) {
    if (!ok) throw std::runtime_error("escape fixture invariant");
}

static void direct(Tables& t) {
    // The first two pieces have linked turns. The last one is pinned.
    int data[]={0,-1,0,0, 0,-1,0,0, 0,1,1,-1};
    double poses[]={0,0,180, 6,0,180, 14,0,180};
    Search s(t,3,data,poses,17,30.);
    Layout a=s.input;
    check(s.feasible(a));
    check(!escape4d::pivot(s,a,2,20.));
    check(escape4d::pivot(s,a,0,20.));
    check(s.feasible(a) && a[0].p.x==a[1].p.x);
    for (int i=0;i<3;++i) check(a[i].id==s.input[i].id);
    check((a[2].p-s.input[2].p).norm2()==0.);
    a=s.input;
    s.deadline=Clock::now();
    check(!escape4d::pivot(s,a,0,20.));
    for (int i=0;i<3;++i) check((a[i].p-s.input[i].p).norm2()==0.);
}

static void sloped() {
    // There is no space to stack the two trapezoids. Use a sloping contact.
    Tables t(7.);
    double shape[]={0,0, 6,0, 2,4, 0,4};
    t.add(shape,4);
    int data[]={0,0,0,-1, 0,0,0,-1};
    double poses[]={0,0,0, 6,0,0};
    Search s(t,2,data,poses,19,30.);
    Layout a=s.input;
    check(escape4d::pivot(s,a,0,12.));
    check(s.feasible(a) && Search::length(a)<12.);
}

static void replay(Tables& t,bool assignment) {
    // Three 6x4 rectangles need at least two columns in a strip of width 10.
    // The area bound is loose, so the run must keep trying a tighter limit.
    int data[]={0,0,0,-1, 0,0,0,-1, 0,0,0,-1};
    double poses[]={0,0,0, 6,0,0, 0,4,0};
    escape4d::pivots=0;
    for (int seed:{17,42,101}) {
        Search s(t,3,data,poses,seed,30.);
        Layout a=Neighborhood(s).run(s.input,32,assignment);
        check(!s.expired() && a.size()==3 && s.feasible(a));
        check(Search::length(a)<=Search::length(s.input));
        for (auto& p:a) std::printf("%a %a %d ",p.p.x,p.p.y,p.id);
        std::printf("%llu %llu ",(unsigned long long)s.evals,(unsigned long long)s.rng());
    }
    std::printf("%u\n",escape4d::pivots);
}

int main() {
    Tables t(10.);
    double shape[]={0,0, 6,0, 6,4, 0,4};
    t.add(shape,4);
    direct(t);
    sloped();
    replay(t,false);
    replay(t,true);
}
"""


class EscapeTest(unittest.TestCase):
    def test_pivot(self):
        with TemporaryDirectory() as tmp:
            exe = Path(tmp) / "fixture"
            subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-O2", "-Wall",
                            "-Wextra", "-DIU_D_ESCAPE_TRACE", "-I", str(NATIVE),
                            "-x", "c++", "-", "-o", str(exe)], input=FIXTURE,
                           text=True, check=True)

            def run(value):
                env = os.environ.copy()
                env.pop("IU_D_ESCAPE", None)
                if value is not None:
                    env["IU_D_ESCAPE"] = value
                return subprocess.check_output([str(exe)], text=True, env=env).splitlines()

            off = run(None)
            self.assertEqual(off, run("0"))
            self.assertEqual(off, run("10"))
            on = run("1")
            self.assertEqual(on, run("1"))
            self.assertEqual(off[0], on[0])  # style 12
            for line in off:
                self.assertEqual(int(line.split()[-1]), 0)
            count = int(on[1].split()[-1])
            self.assertGreater(count, 0)
            print(f"style14 pivots across three fixed seeds: off=0 on={count}")


if __name__ == "__main__":
    unittest.main()
