"""Fixed-work CPU comparison. Run from the repository root, for example:

python -m solver.cutting.native.compare data/orders/dev3-105-pcs.json \
    --cpp-dir /path/to/cpp --rust-dir /path/to/rust --repeat 3

Each timed unit is a search call returning one marker for the selected mix.
The warm call retains geometry and grid caches but resets the population
archive so both phases use the same seed, chromosomes and generation count.
Only returned markers are checked, not every internal candidate.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

NATIVE = dict(style=20, levels=32)
POPULATION = dict(rows=96, batch=8, cuda=False)
GENERATIONS = 2
GUARD_S = 120.0
EPS = 1e-8
COUNTERS = {
    "native": ("profiles", "probes", "pairs", "evals"),
    "population": ("profiles", "cpu_layouts", "generations", "anchored_layouts", "inherited_items"),
}


def measure(path, seed):
    from checker import Checker
    from ..model import Order, by_size
    from ..population import Population
    from . import Native

    raw = path.read_bytes()
    data = json.loads(raw)
    checker = Checker(data, cache=False)
    order = Order(data, "free", {})
    # Use two sets, favouring distinct sizes without exceeding demand.
    active = [i for i, n in enumerate(order.demand) if n]
    mix = [0] * len(order.demand)
    for i in active[:2]:
        mix[i] = min(2, order.demand[i]) if len(active) == 1 else 1
    mix = tuple(mix)
    order.validate_mix(mix)
    items = order.items(mix)
    result = {}
    for family, keys in COUNTERS.items():
        native = Native(order)
        pop = Population(native, **POPULATION) if family == "population" else None
        solver = pop or native
        try:
            for phase in ("cold", "warm"):
                if pop:
                    pop.states.clear()
                solver.stats.clear()
                start = perf_counter()
                if pop:
                    poses = pop.search(items, seed, generations=GENERATIONS)
                else:
                    poses = native.search(items, seed, seconds=GUARD_S, **NATIVE)
                seconds = perf_counter() - start

                errors = []
                counts = {k: int(solver.stats[k]) for k in keys}
                if not pop and seconds >= GUARD_S:
                    errors.append("Native safety timeout reached")
                # A construction can already attain the exact lower bound,
                # in which case polishing requires zero optimizer evaluations.
                required = ("profiles", "cpu_layouts") if pop else ("profiles", "probes", "pairs")
                missing = [k for k in required if counts[k] <= 0]
                if missing:
                    errors.append("Missing work counters " + ", ".join(missing))
                if pop and counts["generations"] != GENERATIONS:
                    errors.append("Incomplete generation count")
                score = {}
                if poses is None:
                    errors.append("Missing marker")
                else:
                    marker = dict(markers=[dict(marker_id=1, spreads=[1])],
                                  placements=order.placements(1, items, poses))
                    score = checker.check(marker, mix=by_size(mix))
                    errors.extend(score["errors"])
                result[f"{family}_{phase}"] = dict(
                    seconds=seconds, counters=counts, length_mm=score.get("length_mm"),
                    valid=bool(score.get("valid")), errors=errors,
                    poses=poses if score.get("valid") else None)
        finally:
            if pop:
                pop.close()
    return dict(sha256=hashlib.sha256(raw).hexdigest(), mix=by_size(mix),
                items=len(items), results=result)


def worker(paths, seed):
    from . import LIB, POPULATION_LIB, library
    from ..population import _decoder, _library

    # Load both ABIs before the first timer, using the production bindings.
    library(LIB)
    _library(POPULATION_LIB)
    _decoder()
    return {p.name: measure(p, seed) for p in paths}


def run_backend(backend, folder, args):
    # Opaque C++ and Rust handles must never cross a library boundary.
    env = dict(os.environ, CUTTING_BACKEND=backend, CUTTING_LIB_DIR=str(folder),
               CUDA_VISIBLE_DEVICES="", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
               MKL_NUM_THREADS="1", RAYON_NUM_THREADS="1", NUMEXPR_NUM_THREADS="1")
    command = [sys.executable, "-B", "-m", "solver.cutting.native.compare",
               str(args.input), "--worker", "--seed", str(args.seed)]
    return json.loads(subprocess.check_output(command, env=env))


def differences(cpp, rust):
    """Compare raw poses in memory and omit them from the compact report."""
    issues = []
    for key in ("valid", "counters"):
        if cpp[key] != rust[key]:
            issues.append(key)
    a, b = cpp.pop("poses"), rust.pop("poses")
    if a is not None and b is not None:
        if len(a) != len(b) or any(abs(x - y) > EPS for p, q in zip(a, b) for x, y in zip(p, q)):
            issues.append("poses")
        if abs(cpp["length_mm"] - rust["length_mm"]) > EPS:
            issues.append("length_mm")
    elif a != b:
        issues.append("missing poses")
    return issues


def compare(args):
    cases = {}
    ok = True
    backends = [("cpp", args.cpp_dir), ("rust", args.rust_dir)]
    for _ in range(args.repeat):
        pair = {k: run_backend(k, directory, args) for k, directory in backends}
        backends.reverse()
        if pair["cpp"].keys() != pair["rust"].keys() or (cases and cases.keys() != pair["cpp"].keys()):
            raise ValueError("Input list changed during comparison")
        for name, ref in pair["cpp"].items():
            other = pair["rust"][name]
            case = cases.setdefault(name, dict(sha256=ref["sha256"], mix=ref["mix"],
                                               items=ref["items"], results={}))
            if case["sha256"] != ref["sha256"] or case["sha256"] != other["sha256"]:
                raise ValueError(f"Input changed during comparison: {name}")
            for key, cpp in ref["results"].items():
                rust = other["results"][key]
                mismatch = differences(cpp, rust)
                passed = not mismatch and all(x["valid"] and not x["errors"] for x in (cpp, rust))
                ok &= passed
                entry = case["results"].setdefault(key, dict(runs=[]))
                entry["runs"].append(dict(cpp=cpp, rust=rust, mismatch=mismatch, passed=passed))
    for case in cases.values():
        for entry in case["results"].values():
            runs = entry["runs"]
            for backend in ("cpp", "rust"):
                times = [r[backend]["seconds"] for r in runs]
                valid = sum(r[backend]["valid"] for r in runs)
                entry[backend] = dict(valid=valid, median_s=median(times),
                                      seconds_per_valid=sum(times) / valid if valid else None)
            if all(r["passed"] for r in runs):
                entry["speedup_cpp_over_rust"] = median(
                    r["cpp"]["seconds"] / r["rust"]["seconds"] for r in runs)
    return dict(passed=ok, seed=args.seed, repeat=args.repeat, rotation="free",
                totals=summarize(cases),
                native=dict(**NATIVE, guard_s=GUARD_S), tolerance_mm=EPS,
                population=dict(**POPULATION, generations=GENERATIONS),
                cpp_dir=str(args.cpp_dir), rust_dir=str(args.rust_dir), orders=cases)


def summarize(cases):
    """Sum per-input median latency. Never report a speed ratio for a failed pair."""
    summary = {}
    for key in next(iter(cases.values()))["results"]:
        entries = [case["results"][key] for case in cases.values()]
        runs = [r for entry in entries for r in entry["runs"]]
        times = {k: sum(e[k]["median_s"] for e in entries) for k in ("cpp", "rust")}
        result = dict(pairs=len(runs), passed=sum(r["passed"] for r in runs),
                      sum_of_medians_s=times)
        if result["passed"] == len(runs) and times["rust"] > 0:
            result["speedup_cpp_over_rust"] = times["cpp"] / times["rust"]
        summary[key] = result
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="One order JSON file or a directory of orders")
    parser.add_argument("--cpp-dir", type=Path)
    parser.add_argument("--rust-dir", type=Path)
    parser.add_argument("--seed", type=int, default=223)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    paths = sorted(args.input.glob("*.json")) if args.input.is_dir() else [args.input]
    if not paths or not all(p.is_file() for p in paths):
        parser.error("No order JSON files found")
    if args.repeat < 1 or not 0 <= args.seed < 2**64:
        parser.error("--repeat must be positive and --seed must fit an unsigned 64-bit integer")
    if args.worker:
        print(json.dumps(worker(paths, args.seed), allow_nan=False))
        return 0
    if not args.cpp_dir or not args.rust_dir:
        parser.error("Provide --cpp-dir and --rust-dir")
    libraries = (args.cpp_dir / "libcutting.so", args.cpp_dir / "libpopulation.so",
                 args.rust_dir / "libcutting_rust.so")
    for lib in libraries:
        if not lib.is_file():
            parser.error(f"Missing {lib}")
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in libraries}
    report = compare(args)
    if any(hashlib.sha256(p.read_bytes()).hexdigest() != hashes[p.name] for p in libraries):
        parser.error("Native library changed during comparison")
    report["libraries_sha256"] = hashes
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
