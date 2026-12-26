#!/usr/bin/env python3
"""Generate research-only host launchers, without changing the source checkout."""
import argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent
CUDA = HERE.parents[1] / "solver" / "cuda"

# CUDA 13 hides this old, still dynamically resolved entry point.
COMPAT = """#include <cuda.h>
#if CUDA_VERSION >= 13000
extern "C" CUresult CUDAAPI cuCtxCreate_v2(CUcontext *, unsigned int, CUdevice);
#endif
"""

COMPRESS = """
    static std::atomic<unsigned> index{0};
    using research::block;
    research::capture("compress", "IUCOMP01", index, {
        block(&p), block(shapes, p.kinds), block(points, p.points),
        block(input, p.pieces), block(pairs, p.pairs)
    });
"""
SLOTS = """
    static std::atomic<unsigned> index{0};
    using research::block;
    research::capture("slots", "IUSLOT01", index, {
        block(&p), block(initial, p.rows * p.capacity * boards),
        block(lengths, p.rows * boards), block(forms, p.variants),
        block(sections, p.spans), block(order, p.layouts * p.objects)
    });
"""


def replace_once(src, old, new):
    if src.count(old) != 1:
        raise SystemExit(f"Unexpected launch.cpp structure at {old!r}")
    return src.replace(old, new)


def inject(solver):
    path = solver.resolve() / "cuda" / "launch.cpp"
    if path.samefile(CUDA / "launch.cpp"):
        raise SystemExit("Use a disposable copy of solver/ outside this source checkout")
    source = path.read_text()
    parts = source.split("    Library lib;")
    if len(parts) != 3 or 'research::capture(' in source:
        raise SystemExit("Expected a fresh copy of solver/cuda/launch.cpp")
    source = parts[0] + COMPRESS + "    Library lib;" + parts[1] + SLOTS + "    Library lib;" + parts[2]
    path.write_text(COMPAT + (HERE / "capture.h").read_text() + "\n" + source)


def replay(target):
    # Keep validation, workspace planning, launch geometry, syncs and copies
    # from the original solver. Retain one context/module across all repetitions.
    src = (CUDA / "launch.cpp").read_text()
    start = src.index("    if (!lib.lib)")
    end = src.index("\n}", start)
    src = src[:start] + """
    (void)ctx; (void)fatbin; (void)expected_uuid; (void)timer; (void)budget_ms;
    if (!lib.lib) return -1;
    mod = active_module;
    size_t avail, total;
    CHECK(cuMemGetInfo_v2(&avail, &total));
    return avail < bytes + (size_t(2) << 30) ? -3 : 0;
""" + src[end:]
    src = replace_once(src, "        if (!end)\n            break;",
                       "        // Always execute p.steps, regardless of score.")
    for name in ("prepare", "fill", "field", "init", "collisions", "update"):
        label = {"prepare": "prepare_slots", "fill": "fill_slots", "init": "initialize"}.get(name, name)
        src = replace_once(src, f"cuLaunchKernel({name},",
                           f'timed_launch("{label}", cuLaunchKernel, {name},')
    target.write_text(src)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="disposable solver/ copy, or --replay output file")
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    (replay if args.replay else inject)(args.path)
