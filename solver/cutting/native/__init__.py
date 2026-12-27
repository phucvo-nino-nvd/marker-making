"""Per-order native geometry cache. All results still go through checker.py."""
from __future__ import annotations

import ctypes as ct
import os
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path

LIB_DIR = Path(os.getenv("CUTTING_LIB_DIR", Path(__file__).resolve().parent)).resolve()
BACKEND = os.getenv("CUTTING_BACKEND", "cpp")
if BACKEND not in ("cpp", "rust"):
    raise ValueError("CUTTING_BACKEND must be cpp or rust")
# pop_create borrows the object owned by iu_create. Never pass one backend's
# opaque pointer to the other, even if stale libraries exist side by side.
LIB = LIB_DIR / ("libcutting_rust.so" if BACKEND == "rust" else "libcutting.so")
POPULATION_LIB = LIB if BACKEND == "rust" else LIB_DIR / "libpopulation.so"
if BACKEND == "rust" and not LIB.is_file():
    raise RuntimeError(f"Missing {LIB}. Run CUTTING_BACKEND=rust ./script/native/build.sh")


@lru_cache(maxsize=2)
def library(path):
    lib = ct.CDLL(str(path.resolve()))
    i, f, p = ct.c_int, ct.c_double, ct.c_void_p
    lib.iu_create.argtypes = [f,i,p,p]
    lib.iu_create.restype = p
    lib.iu_destroy.argtypes = [p]
    lib.iu_destroy.restype = None
    lib.iu_search.argtypes = [p,i,p,p,ct.c_uint64,i,i,f,p,p]
    lib.iu_search.restype = i
    return lib


def native_available():
    return LIB.is_file()


class Native:
    def __init__(self, order):
        self.lib = library(LIB)
        self.order = order
        self.ptr = None
        counts = (ct.c_int*len(order.shapes))(*(len(p.points) for p in order.shapes))
        flat = (ct.c_double*(2*sum(counts)))(*(x for p in order.shapes for v in p.points for x in v))
        self.ptr = self.lib.iu_create(order.width,len(counts),counts,flat)
        if not self.ptr:
            raise ValueError("Không thể tạo đường biên để giác.")
        self.stats = Counter()
        self.inputs = {}

    def __del__(self):
        if getattr(self, "ptr", None):
            self.lib.iu_destroy(self.ptr)

    def encode(self, items):
        groups = {}
        values = []
        for it in items:
            group = groups.setdefault(it.set_id, len(groups)) if self.order.rotation=="set" else -1
            values.extend((it.shape, -1 if it.angle<0 else int(it.angle==180), int(it.lock is not None), group))
        return (ct.c_int*len(values))(*values)

    def search(self, items, seed, style=0, levels=64, seconds=.1, initial=None):
        t = time.monotonic()
        n = len(items)
        if items not in self.inputs:
            self.inputs[items] = self.encode(items)
        data = self.inputs[items]
        poses = ct.c_double*(3*n)
        warm = None
        if initial is not None or any(it.lock for it in items):
            if initial is not None and len(initial) != n:
                raise ValueError("Thiếu chi tiết trong sơ đồ ban đầu.")
            coords = [it.lock or (initial[j] if initial is not None else (0.,0.,0))
                      for j, it in enumerate(items)]
            warm = poses(*(x for x0,y0,deg in coords for x in (x0,y0,deg)))
        out, log = poses(), (ct.c_double*16)()
        code = self.lib.iu_search(self.ptr,n,data,warm,seed,style,levels,max(0.,seconds),out,log)
        self.stats["calls"] += 1
        self.stats["seconds"] += time.monotonic()-t
        if code != 1:
            self.stats["failed" if code < 0 else "infeasible"] += 1
            return None
        self.stats["probes"] += int(log[0])
        self.stats["pairs"] += int(log[1])
        self.stats["profiles"] = int(log[2])
        self.stats["evals"] += int(log[3])
        return [(out[3*i],out[3*i+1],int(out[3*i+2])) for i in range(n)]
