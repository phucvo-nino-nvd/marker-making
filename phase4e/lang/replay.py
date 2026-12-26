"""Profile one stage of Neighborhood::load, with a shared C ABI and fixed inputs."""
import argparse
import ctypes as ct
from hashlib import sha256
import json
from math import ceil, inf, nextafter
import os
from pathlib import Path
from statistics import median
import subprocess

from order_profile.native_replay import ROOT, marker

HERE = Path(__file__).resolve().parent


class Box(ct.Structure):
    _fields_ = [(k, ct.c_double) for k in ("x", "y", "hx", "hy")]+[("id", ct.c_int32)]


def build(out):
    cc, cxx = os.environ.get("GCC", "gcc"), os.environ.get("GXX", "g++")
    rust = os.environ.get("RUSTC", "rustc")
    avx = "avx2" in Path("/proc/cpuinfo").read_text().split()
    libraries, records = {}, {}

    def compile_lib(label, source, args):
        lib = out/(label+".so")
        cmd = [*args, str(HERE/source), "-o", str(lib)]
        subprocess.run(cmd, check=True)
        records[label] = dict(command=cmd, sha256=sha256(lib.read_bytes()).hexdigest(),
                              source_sha256=sha256((HERE/source).read_bytes()).hexdigest(),
                              compiler=subprocess.check_output([args[0], "--version"], text=True).splitlines()[0])
        return ct.CDLL(str(lib))

    common = ["-O3", "-fPIC", "-shared", "-ffp-contract=off", "-march=x86-64"]
    bench = compile_lib("harness", "harness.c", [cc, "-std=c11", *common]).bench
    ptr, size = ct.c_void_p, ct.c_size_t
    bench.argtypes = [ptr, ptr, size, ptr, ptr, size, size]
    bench.restype = ct.c_uint64
    for simd in ([False, True] if avx else [False]):
        tag = "avx2" if simd else "scalar"
        flags = common + (["-mavx2", "-DSIMD"] if simd else [])
        libraries["c_"+tag] = compile_lib("c_"+tag, "gather.c", [cc, "-std=c11", *flags])
        libraries["cpp_"+tag] = compile_lib("cpp_"+tag, "gather.c", [cxx, "-x", "c++", "-std=c++17", *flags])
        flags = [rust, "--edition=2021", "--crate-type", "cdylib", "-Copt-level=3",
                 "-Cpanic=abort", "-Ctarget-cpu=x86-64"]
        if simd:
            flags.extend(["-Ctarget-feature=+avx2", "--cfg", "simd"])
        libraries["rust_"+tag] = compile_lib("rust_"+tag, "gather.rs", flags)
    return bench, libraries, records


def fixture(folder):
    meta, order, _, _, items, initial = marker(folder, 45)
    boxes = []
    for item, start in zip(items, initial):
        x, y, degrees = item.lock or start
        shape = order.shapes[item.shape]
        hx, hy = .5*shape.width, .5*shape.height
        boxes.append(Box(x+hx, y+hy, hx, hy, 2*item.shape+int(degrees == 180)))
    return meta, boxes


def boundaries():
    # Contacts, one-ULP changes, zero displacement and all four SIMD tails.
    v = [0., 2., nextafter(2., 0.), nextafter(2., inf), -2., 1., -1.]
    return [Box(x, y, 1., 1., 0) for x in v for y in v]


def measure(bench, libraries, boxes, index, reps, budget):
    n = len(boxes)
    pairs = n*(n-1)//2
    if not 1 <= n <= 4096 or ct.sizeof(Box) != 40:
        raise ValueError("Unexpected box count or ABI")
    a = (Box*n)(*boxes)
    oracle = [(i << 32) | j for i, b in enumerate(boxes) for j, c in enumerate(boxes[:i])
              if abs(b.x-c.x) < b.hx+c.hx and abs(b.y-c.y) < b.hy+c.hy]
    expected = bytes((ct.c_uint64*len(oracle))(*oracle))
    scratch = (ct.c_double*(2*n))()
    out = (ct.c_uint64*max(1, pairs))()
    passes = max(1, ceil(budget/max(pairs, 1)))
    names = list(libraries)
    start = index % len(names)
    seq = names[start:]+names[:start]
    sequence = [seq if (i+index)%2 == 0 else seq[::-1] for i in range(-1, reps)]
    runs = {name: [] for name in names}
    for step, labels in enumerate(sequence):
        for label in labels:
            ct.memset(out, 0xff, ct.sizeof(out))
            elapsed = bench(libraries[label].gather, a, n, scratch, out, passes if step else 1, len(oracle))
            if not elapsed or ct.string_at(out, len(expected)) != expected:
                raise RuntimeError((index, label, "pair count/order mismatch or invalid time"))
            if step:
                runs[label].append(elapsed)
    return dict(n=n, pairs=pairs, hits=len(oracle), boxes_sha256=sha256(bytes(a)).hexdigest(),
                output_sha256=sha256(expected).hexdigest(), passes=passes, sequence=sequence,
                elapsed_ns=runs, median_ns={name: median(v)/passes for name, v in runs.items()})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--reps", type=int, default=7)
    cli.add_argument("--pairs", type=int, default=2_000_000, help="minimum box pairs per timed batch")
    cli.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    opt = cli.parse_args()
    folders = sorted(p.parent for p in opt.root.glob("*/45.json"))
    if (len(folders) != 11 or {p.name for p in folders} != {p.stem for p in (ROOT/"data/orders").glob("*.json")}
            or opt.cpu not in os.sched_getaffinity(0) or min(opt.reps, opt.pairs) < 1):
        cli.error("Check 11 snapshots, CPU, repetitions and pair budget")
    for name in ("OMP", "OPENBLAS", "MKL", "NUMEXPR", "RAYON"):
        os.environ[name+"_NUM_THREADS"] = "1"
    opt.out = opt.out.resolve()
    opt.out.mkdir(parents=True, exist_ok=False)
    bench, libs, builds = build(opt.out)
    os.sched_setaffinity(0, {opt.cpu})
    if os.sched_getaffinity(0) != {opt.cpu}:
        raise RuntimeError("Pin failed")
    edge = measure(bench, libs, boundaries(), 0, 1, 10_000)
    samples = []
    for i, folder in enumerate(folders):
        meta, boxes = fixture(folder)
        result = measure(bench, libs, boxes, i, opt.reps, opt.pairs)
        samples.append(dict(order=folder.name, **meta, **result))
    total = {k: sum(row["median_ns"][k] for row in samples) for k in libs}
    summary = {k: dict(ns_11=total[k], vs_cpp_scalar=total["cpp_scalar"]/total[k],
                       vs_cpp_same_isa=total["cpp_"+k.split("_")[1]]/total[k]) for k in libs}
    report = dict(settings=vars(opt), builds=builds, edge=edge, samples=samples, summary=summary)
    (opt.out/"report.json").write_text(json.dumps(report, indent=2, default=str, allow_nan=False)+"\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
