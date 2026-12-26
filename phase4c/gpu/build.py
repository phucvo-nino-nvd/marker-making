"""Build a private Native shared library with CUDA only in style 14."""
import argparse
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from order_profile.native_replay import FLAGS, SRC, sources


HERE = Path(__file__).resolve().parent


def inject(source, key, replacement):
    if source.count(key) != 1:
        raise ValueError(f"Expected exactly one source anchor {key!r}")
    return source.replace(key, replacement)


def private_sources(replay, population=False):
    files = sources()
    for name in ("device.hpp", "cache.hpp", "placement.inc", "backend.cu"):
        files[name] = (HERE / name).read_text(encoding="utf-8")
    if population:
        for name in ("repair.cpp", "kernel.cpp", "grid.hpp"):
            key = f"population/{name}"
            files[key] = (SRC / key).read_text(encoding="utf-8")
    place = files["place.hpp"]
    place = inject(place, '#include "profile.hpp"', '#include "profile.hpp"\n#include "device.hpp"')
    place = inject(place, "struct Tables : Catalogue {", """#include "cache.hpp"
struct Tables : Catalogue {
    std::unique_ptr<Gpu4C> gpu;
    std::array<uint64_t,8> gpu_stats{};
    bool gpu_failed=false;""")
    place = inject(place, "struct Search {", "struct Search {\n    bool gpu_style14=false;")
    place = inject(place, "    Placed place(", '#include "placement.inc"\n    Placed place(')
    turn = "        for (int t=0; t<=(free_turn?1:0); ++t) {"
    place = inject(place, turn, """        if (search.gpu_style14 &&
            try_accelerated(a,ids,b,free_turn,levels,weight,top,step,best)) return best;
""" + turn)
    files["place.hpp"] = place
    kernel = files["kernel.cpp"]
    style = "a=Neighborhood(s).run(s.input,levels,true);"
    kernel = inject(kernel, style, "s.gpu_style14=true;\n            " + style)
    if replay:
        # Match the private failure counter convention in phase3a.energy_replay.
        gate = "if (a.empty() || !s.feasible(a)) return 0;"
        start = kernel.index("stats[0]=")
        stats = kernel[start:kernel.index("return 1;", start)]
        kernel = inject(kernel, gate, gate.replace("return 0;", "{" + stats + "return 0;}"))
    files["kernel.cpp"] = kernel + """
extern "C" int iu_gpu_stats(void* ptr,uint64_t* out) {
    if (!ptr || !out) return 0;
    const auto& stats=static_cast<iu::Tables*>(ptr)->gpu_stats;
    std::copy(stats.begin(),stats.end(),out);
    return 1;
}
"""
    return files


def linkage(path, expected):
    def read(*cmd):
        return subprocess.check_output([*cmd, str(path)], text=True,
                                       env=dict(os.environ, LC_ALL="C")).splitlines()

    exports = {row.split()[-1].split("@")[0]
               for row in read("nm", "-D", "--defined-only") if row.strip()}
    if expected - exports:
        raise RuntimeError(f"{path.name} missing exports {sorted(expected - exports)}")
    imports = [line.strip() for line in read("nm", "-D", "-C", "--undefined-only")
               if "iu4c::" in line or "iu::" in line]
    dynamic = [row.strip() for row in read("readelf", "-d")
               if any(tag in row for tag in ("(NEEDED)", "(RPATH)", "(RUNPATH)"))]
    if imports and not any("[libcutting.so]" in row for row in dynamic):
        raise RuntimeError(f"Unlinked native imports in {path.name}: {imports}")
    return dict(exports=sorted(expected), native_imports=imports, dynamic=dynamic)


def smoke_pair(cutting, population):
    # Cross the actual pointer boundary and force both orientations through
    # Tables::get. No solver search, CUDA call, GPU lease or checkpoint needed.
    native, pop = ct.CDLL(str(cutting)), ct.CDLL(str(population))
    p, i, d = ct.c_void_p, ct.c_int, ct.c_double
    native.iu_create.argtypes, native.iu_create.restype = [d, i, p, p], p
    native.iu_destroy.argtypes, native.iu_destroy.restype = [p], None
    native.iu_gpu_stats.argtypes, native.iu_gpu_stats.restype = [p, p], i
    pop.pop_create.argtypes, pop.pop_create.restype = [p, i], p
    pop.pop_destroy.argtypes, pop.pop_destroy.restype = [p], None
    pop.pop_prepare.argtypes, pop.pop_prepare.restype = [p, i, p, p, d], i
    points = (d * 8)(0, 0, 8, 0, 8, 8, 0, 8)
    table = native.iu_create(32., 1, (i * 1)(4), points)
    if not table:
        raise RuntimeError("iu_create failed in population ABI check")
    try:
        ptr = pop.pop_create(table, 32)
        if not ptr:
            raise RuntimeError("pop_create failed in population ABI check")
        try:
            profiles = pop.pop_prepare(ptr, 1, (i * 1)(0), (i * 1)(-1), -1.)
        finally:
            pop.pop_destroy(ptr)
        stats = (ct.c_uint64 * 8)()
        if profiles != 4 or native.iu_gpu_stats(table, stats) != 1 or any(stats):
            raise RuntimeError("Population corrupted native table or missed orientation pairs")
        return dict(pop_profiles=profiles, gpu_stats=list(stats))
    finally:
        native.iu_destroy(table)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path, help="fresh path to .so")
    cli.add_argument("--min-items", type=int, default=96)
    cli.add_argument("--pack", action="store_true")
    cli.add_argument("--population", action="store_true",
                     help="build and check an adjacent libpopulation.so using the same headers")
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--replay", action="store_true",
                       help="also emit CPU-compatible stats for rejected layouts")
    group.add_argument("--no-pairs", action="store_true",
                       help="timing only, omit coarse GPU queries from the pairs counter")
    args = cli.parse_args()
    out = args.output.absolute()
    if args.min_items < 1 or out.exists():
        cli.error("Expected a positive item threshold and a fresh output path")
    pop_out = out.with_name("libpopulation.so")
    if args.population and (out.name != "libcutting.so" or pop_out.exists()):
        cli.error("--population requires fresh sibling paths libcutting.so and libpopulation.so")
    code = private_sources(args.replay, args.population)
    cxx = os.getenv("CXX", "c++")
    defines = ["-DIU_C_CPU", f"-DIU_GPU_MIN_ITEMS={args.min_items}"]
    if args.pack:
        defines.append("-DIU_C_PACK")
    if args.no_pairs:
        defines.append("-DIU_GPU_NO_PAIRS")
    cpu = [cxx, *(flag for flag in FLAGS if flag != "-shared"), *defines,
           "-c", "kernel.cpp", "-o", "kernel.o"]
    cuda = ["nvcc", "-std=c++17", "-O3", "-DNDEBUG", "-arch=sm_80", "--fmad=false",
            "-Xcompiler=-fPIC,-pthread", *defines, "--shared", "backend.cu",
            "kernel.o", "-o", "libcutting.so"]
    pop_cmd = [cxx, *FLAGS, "-march=native", *defines, "population/repair.cpp",
               "-Wl,-z,defs,--as-needed", "-L.", "-l:libcutting.so", "-Wl,-rpath,$ORIGIN",
               "-o", "libpopulation.so"]
    metadata = {}
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="iu-gpu-build-", dir=out.parent) as tmp:
        for name, content in code.items():
            path = Path(tmp) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        subprocess.run(cpu, cwd=tmp, check=True)
        subprocess.run(cuda, cwd=tmp, check=True)
        target = Path(tmp) / "libcutting.so"
        if args.population:
            subprocess.run(pop_cmd, cwd=tmp, check=True)
            pop_target = Path(tmp) / "libpopulation.so"
            metadata["cutting_linkage"] = linkage(
                target, {"iu_create", "iu_destroy", "iu_search", "iu_search4_version", "iu_gpu_stats"})
            metadata["population"] = dict(
                path=str(pop_out), command=pop_cmd, sha256=hashlib.sha256(pop_target.read_bytes()).hexdigest(),
                linkage=linkage(pop_target, {"pop_create", "pop_destroy", "pop_prepare", "pop_batch",
                                             "repair_batch", "repair_launch"}),
                smoke=smoke_pair(target, pop_target))
            os.link(pop_target, pop_out)
        os.link(target, out)
    print(json.dumps(dict(path=str(out), cpu=cpu, cuda=cuda, replay=args.replay,
                          sha256=hashlib.sha256(out.read_bytes()).hexdigest(),
                          sources={k: hashlib.sha256(v.encode()).hexdigest() for k, v in code.items()},
                          **metadata)))


if __name__ == "__main__":
    main()
