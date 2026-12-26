"""Bytewise Energy loss/gradient differential test for the opt-in CPU arms."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from order_profile.native_replay import SRC
from phase3a.energy_replay import ARMS, COMMON


FIXTURE = r"""
#include "relax.hpp"
#include <cstdio>
using namespace iu;

int main() {
    constexpr int n=6;
    double poly[]={0,0, 2,0, 2,0.5, 1,0.5, 1.8,1.4, 1,2, 0,1.75};
    Tables table(10);
    table.add(poly,7);
    int data[4*n]{};
    double initial[3*n]{}, weights[n*n]{};
    for (int i=0; i<n; ++i) {
        data[4*i+1]=i%2;
        data[4*i+2]=(i==3);
        data[4*i+3]=-1;
    }
    for (int i=0; i<n*n; ++i) weights[i]=1.+i/11.;
    Search search(table,n,data,initial,223,60.);
    const Layout& a=search.input;
    Field x(n),g(n);
    V lim=(a[0].half+a[1].half)*Energy::factor;
    double bounds[]={-lim.x,std::nextafter(-lim.x,0.),0.,std::nextafter(lim.x,0.),
                     lim.x,std::nextafter(lim.x,INF)};
    for (int pairs=0; pairs<n; ++pairs) {
        Energy f(search,a,10.);
        // Shared endpoint, even and odd pair counts. Keep the same Near
        // objects so that hints must remain correct across large jumps.
        for (int j=1; j<=pairs; ++j) {
            auto band=table.get(a[0].id,a[j].id);
            if (band.right->segments.size()<2) return 1;
            f.near.push_back({0,j,band,lim});
        }
        for (int step=0; step<256; ++step) {
            for (int j=1; j<n; ++j) {
                if (step<36) x[j]={bounds[(step+j)%6],bounds[(step/6+2*j)%6]};
                else x[j]={4.*search.random()-2.,4.*search.random()-2.};
            }
            f.reference=x;
            f.weights=step%2 ? weights : nullptr;
            f.pressure=step%3 ? 0. : .125;
            double loss=f(x,g);
            if (!std::isfinite(loss) || g[3].norm2()!=0.) return 2;
            std::fwrite(&loss,sizeof(double),1,stdout);
            for (V v:g) {
                std::fwrite(&v.x,sizeof(double),1,stdout);
                std::fwrite(&v.y,sizeof(double),1,stdout);
            }
        }
    }
}
"""


class EnergyTest(unittest.TestCase):
    def test_gradient(self):
        if not Path("/proc/cpuinfo").exists() or "avx2" not in Path("/proc/cpuinfo").read_text().split():
            self.skipTest("Requires Linux with AVX2")
        flags = [f for f in COMMON if f not in ("-fPIC", "-shared")]
        compiler = os.environ.get("CXX", "c++")
        with TemporaryDirectory(prefix="iu-energy-test-") as tmp:
            outputs = {}
            for label, extra in {"stock": [], **ARMS}.items():
                exe = Path(tmp) / label
                subprocess.run([compiler, *flags, *extra, "-I", str(SRC), "-x", "c++", "-", "-o", str(exe)],
                               input=FIXTURE, text=True, check=True)
                outputs[label] = subprocess.check_output([str(exe)])
            self.assertEqual(len(outputs["scalar"]), 6 * 256 * 13 * 8)
            for label, raw in outputs.items():
                with self.subTest(label=label):
                    self.assertTrue(raw == outputs["scalar"], "Loss or gradient differs from scalar")


if __name__ == "__main__":
    unittest.main()
