"""Paired fixed-work CPU replay, pinned externally with taskset -c CPU.

python -m phase3a.energy_replay BASELINE --output energy.json --lib-dir energy-libs

Each arm uses the same compiler, ISA and flags. Timings are for iu_search only.
The checkpoint checker, native input encoding and warm-up are outside the timer.
"""
import argparse
import ctypes as ct
import hashlib
from itertools import permutations, product
import json
import os
from pathlib import Path
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from order_profile.native_replay import FLAGS, LEVELS, STYLES, TIMEOUT, marker, sources


ARMS = {"scalar": ["-DIU_ENERGY_CONTROL"], "avx2": ["-DIU_ENERGY_AVX2"], "hint": ["-DIU_ENERGY_HINT"]}
COMMON = [*FLAGS, "-mavx2", "-ffp-contract=off"]
COUNTERS = ("probes", "pairs", "profiles", "native_evals")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def build(directory, arms, compiler):
    # The production ABI leaves stats unwritten on return 0. In this private
    # build only, export the same four counters after that feasibility test.
    files = sources()
    if any(name not in files["relax.hpp"] for name in ("IU_ENERGY_AVX2", "IU_ENERGY_HINT")):
        raise ValueError("Source root does not contain the candidate implementations")
    src = files["kernel.cpp"]
    gate = "if (a.empty() || !s.feasible(a)) return 0;"
    if src.count(gate) != 1:
        raise ValueError("Recheck kernel failure gate before measuring")
    stats = src[src.index("stats[0]="):src.index("return 1;", src.index("stats[0]="))]
    files["kernel.cpp"] = src.replace(gate, gate.replace("return 0;", "{" + stats + "return 0;}"))
    directory.mkdir(parents=True, exist_ok=True)
    paths = {name: directory / f"{name}.so" for name in arms}
    if any(p.exists() for p in paths.values()):
        raise FileExistsError("Use a fresh --lib-dir for each replay")
    with TemporaryDirectory(prefix="iu-energy-build-") as tmp:
        for filename, data in files.items():
            (Path(tmp) / filename).write_text(data, encoding="utf-8")
        for arm, path in paths.items():
            subprocess.run([compiler, *COMMON, *ARMS[arm], "kernel.cpp", "-o", str(path)],
                           cwd=tmp, check=True)
    return paths, {k: sha(v.encode()) for k, v in files.items()}


def run_sample(paths, case, key, repeats, offset):
    from solver.cutting import native
    from solver.cutting.model import by_size
    from solver.cutting.solver import simple_marker

    meta, order, checker, mix, items, initial = case
    workers = {}
    for label, path in paths.items():
        with patch.object(native, "LIB", path):
            workers[label] = native.Native(order)

    n = len(items)
    data = workers["scalar"].encode(items)
    PoseArray = ct.c_double * (3*n)
    coords = (it.lock or initial[i] for i, it in enumerate(items))
    warm = PoseArray(*(v for pose in coords for v in pose))
    orders = list(permutations(paths))
    first = orders[offset % len(orders)]
    sequence = [first[::-1], *(first if i % 2 == 0 else first[::-1] for i in range(repeats))]
    runs = {k: [] for k in paths}
    checked = {}
    for labels in sequence:
        for label in labels:
            w = workers[label]
            out, stats = PoseArray(), (ct.c_double*16)()
            start = perf_counter()
            code = w.lib.iu_search(w.ptr, n, data, warm, key["seed"], key["style"],
                                   LEVELS, TIMEOUT, out, stats)
            wall = perf_counter() - start
            if code not in (0, 1) or wall >= TIMEOUT:
                raise RuntimeError(f"{label} search returned {code}, wall={wall:.6f}")
            raw = bytes(out) if code == 1 else None
            if raw is not None and raw not in checked:
                poses = [(out[3*i], out[3*i+1], int(out[3*i+2])) for i in range(n)]
                trial = simple_marker(mix, order, items, poses)
                checked[raw] = checker.check(trial, rotation="free", mix=by_size(mix))
            verdict = checked.get(raw, {})
            runs[label].append(dict(seconds=wall, code=code, pose_sha256=sha(raw) if raw else None,
                                    checker_valid=verdict.get("valid"), length_mm=verdict.get("length_mm"),
                                    errors=verdict.get("errors", []),
                                    **dict(zip(COUNTERS, map(int, stats[:4])))))
    ref = runs["scalar"][0]
    times = {label: median(r["seconds"] for r in values[1:]) for label, values in runs.items()}
    results = {}
    for label, values in runs.items():
        same_work = all(all(v[k] == ref[k] for k in COUNTERS) for v in values)
        same_output = all(v["code"] == ref["code"] and v["pose_sha256"] == ref["pose_sha256"]
                          for v in values)
        ok = same_work and same_output and all(not v["code"] or v["checker_valid"] for v in values)
        results[label] = dict(matched=ok, work_equal=same_work, output_equal=same_output,
                              median_s=times[label], speedup=times["scalar"] / times[label],
                              warm=values[0], timed=values[1:])
    return dict(**key, **meta, sequence=sequence, arms=results, feasible=bool(ref["code"]),
                native_evals=ref["native_evals"], matched=all(v["matched"] for v in results.values()))


def aggregate(rows, arms):
    def measure(label):
        base = sum(r["arms"]["scalar"]["median_s"] for r in rows)
        elapsed = sum(r["arms"][label]["median_s"] for r in rows)
        ratios = [r["arms"][label]["speedup"] for r in rows]
        return dict(seconds=elapsed, speedup=base / elapsed if elapsed else None,
                    median_speedup=median(ratios) if rows else None,
                    faster=sum(r > 1 for r in ratios))

    return dict(n=len(rows), native_evals=sum(r["native_evals"] for r in rows),
                arms={label: measure(label) for label in arms})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--lib-dir", type=Path)
    parser.add_argument("--orders", nargs="+")
    parser.add_argument("--variants", nargs="+", choices=["b3", "b2"], default=["b3", "b2"])
    parser.add_argument("--checkpoints", nargs="+", type=int, choices=[120, 600], default=[120, 600])
    parser.add_argument("--seeds", nargs="+", type=int, default=[223])
    parser.add_argument("--arms", nargs="+", choices=["avx2", "hint"], default=["avx2", "hint"])
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args()
    if args.repeats < 1 or any(not 0 <= s < 2**63 for s in args.seeds):
        parser.error("Need positive repeats and seeds in [0, 2**63)")
    if args.output.exists():
        parser.error("Use a fresh output path")
    if "avx2" not in Path("/proc/cpuinfo").read_text().split():
        parser.error("An AVX2 CPU is required for the matched build flags")
    for name in ("OMP", "OPENBLAS", "MKL", "NUMEXPR"):
        os.environ[name + "_NUM_THREADS"] = "1"
    os.environ.update(RAYON_NUM_THREADS="1", CUDA_VISIBLE_DEVICES="")
    orders = args.orders or sorted({p.name for v in args.variants
                                   for p in (args.baseline / v).glob("*") if p.is_dir()})
    if not orders:
        parser.error("No checkpoint orders")
    compiler = os.environ.get("CXX", "c++")
    arms = ["scalar", *dict.fromkeys(args.arms)]
    rows, errors = [], []
    with TemporaryDirectory(prefix="iu-energy-") as tmp:
        paths, hashes = build((args.lib_dir or Path(tmp)).resolve(), arms, compiler)
        binaries = {label: sha(path.read_bytes()) for label, path in paths.items()}
        if len(set(binaries.values())) != len(arms):
            raise ValueError("Identical binaries across arms, check macros and source paths")
        for order in orders:
            for variant, checkpoint in product(args.variants, args.checkpoints):
                key = dict(order=order, variant=variant, checkpoint_s=checkpoint)
                try:
                    case = marker(args.baseline / variant / order, checkpoint)
                except (OSError, ValueError, IndexError, KeyError, TypeError) as exc:
                    errors.append(dict(key, error=str(exc)))
                    continue
                for seed, style in product(args.seeds, STYLES):
                    sample = dict(key, seed=seed, style=style)
                    try:
                        rows.append(run_sample(paths, case, sample, args.repeats, len(rows)))
                    except (RuntimeError, ValueError) as exc:
                        errors.append(dict(sample, error=str(exc)))
            print(f"{order}  {len(rows)} samples, {len(errors)} errors", flush=True)

    good = [r for r in rows if r["matched"] and r["feasible"]]
    excluded = [r for r in rows if r["matched"] and not r["feasible"]]
    unmatched = len(rows) - len(good) - len(excluded)
    report = dict(scope="Warm iu_search only. Speedup = scalar / arm. Matched feasible samples only in summary.",
                  compiler=subprocess.check_output([compiler, "--version"], text=True).splitlines()[0],
                  flags={label: COMMON + ARMS[label] for label in arms},
                  cpu_affinity=sorted(os.sched_getaffinity(0)), levels=LEVELS, timeout_s=TIMEOUT,
                  repeats=args.repeats, build_source_sha256=hashes, library_sha256=binaries,
                  summary=aggregate(good, arms), infeasible=aggregate(excluded, arms),
                  by_style={s: aggregate([r for r in good if r["style"] == s], arms) for s in STYLES},
                  n_unmatched=unmatched, errors=errors, samples=rows)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"]), flush=True)
    if errors or unmatched or not rows:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
