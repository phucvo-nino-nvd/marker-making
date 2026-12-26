"""Boundary and cache checks on a throwaway instrumented copy."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase

from order_profile.native_replay import SRC
from .replay import ARMS, generate


FIXTURE = r"""
#include "relax.hpp"
using namespace iu;

static void verify(bool ok) {
    if (!ok) throw std::logic_error("Energy fixture");
}

static void bracket(Band band) {
    const auto& p=*band.left;
    verify(std::isfinite(p.x_floor));
    auto probe=[&](double at) {
        for (double y: {std::nextafter(at,-INF),at,std::nextafter(at,INF)}) {
            if (std::abs(y)>p.half) continue;
            verify(p.x_floor<=p.x(y));
            for (double x: {0.,-0.,-p.x(y),-p.x_floor,band.right->x(-y)}) {
                for (double u: {std::nextafter(x,-INF),x,std::nextafter(x,INF)}) {
                    Projection a,b;
                    verify(a.inside(band,{u,-y})==b.inside<true>(band,{u,-y}));
                    verify(std::memcmp(&a.d,&b.d,sizeof(V))==0);
                    verify(a.best==b.best);
                }
            }
        }
    };
    for (auto& s:p.segments) { probe(s.lo); probe(s.hi); }
    for (int bin=0; bin<=Profile::BINS; ++bin) probe(bin/p.scale-p.half);
}

static void memo(Tables& t) {
    int data[]={0,-1,0,-1, 0,-1,0,-1};
    double init[]={0,1,0, 4,1,0};
    Search s(t,2,data,init,123,10.);
    Field x{s.input[0].p,s.input[1].p},g(2),h(2);
    Energy reused(s,s.input,30.);
    for (double dx: {4.,4.,4.01,4.01,14.,4.,4.}) {
        x[1].x=x[0].x+dx;
        for (double weight: {1.,2.}) {
            double weights[]={1.,weight,weight,1.};
            Energy fresh(s,s.input,30.);
            reused.weights=fresh.weights=weights;
            double a=reused(x,g);
            double b=fresh(x,h);
            verify(std::memcmp(&a,&b,sizeof(double))==0);
            verify(std::memcmp(g.data(),h.data(),2*sizeof(V))==0);
        }
    }
}

int main() {
    Tables t(40.);
    double box[]={0,0, 5,0, 5,4, 0,4};
    double ledge[]={0,0, 7,0, 7,2, 3,2, 3,5, 0,5};
    double slope[]={0,0, 6.3,.00004, 7.1,4.5, 2.1,6.9};
    t.add(box,4); t.add(ledge,6); t.add(slope,4);
    for (int i=0;i<6;++i) for (int j=0;j<6;++j)
        for (bool vertical: {true,false}) bracket(t.band(i,j,vertical));
    memo(t);
}
"""


class EnergyTest(TestCase):
    def test_boundaries_and_reuse(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "proof"
            out.mkdir()
            generate(SRC, out, False)
            exe = out / "check"
            cmd = [os.environ.get("GXX", "g++"), "-std=c++17", "-O3", "-DIU_C_CPU",
                   *ARMS["proof"], "-I", str(out), "-x", "c++", "-", "-o", str(exe)]
            subprocess.run(cmd, check=True, input=FIXTURE, text=True)
            subprocess.run([exe], check=True)
