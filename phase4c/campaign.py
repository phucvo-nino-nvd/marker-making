"""Paired cold-start waves. One seed, one budget, two CPUs per order."""
import argparse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import csv
import json
import math
import os
from pathlib import Path
import platform
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from phase3a.paired import child_env, sha
from phase3a.summarize import load, pool
from phase3b import trial
from phase3b.audit_results import pooled_hit, require
from phase3b.review import use_reference, REFERENCE
from phase4a.audit import inspect, group
from phase4a.campaign import inputs
from phase4c.build import MODES, validate

NATIVE_SOURCE = Path("solver/cutting/native")
CHECKER = Path("original/checker.py")


def config(tag):
    parts = tag.split("+") if tag != "finish" else []
    kernels = set(MODES) - {"stock"}
    if not set(parts) <= kernels | {"rust"} or len(set(parts)) != len(parts):
        raise ValueError(tag)
    selected = kernels.intersection(parts)
    if len(selected) > 1:
        raise ValueError("Select a single native kernel")
    lib = Path("pairs4c", next(iter(selected), "stock"))
    return dict(lib=str(lib), rust="rust" in parts)


def checked_pairs(settings):
    # Resolve and validate *all* arms before creating any output or launching
    # a trial. Neither the stock control nor rust-only may use loose .so files.
    files, binaries = {}, {}
    for directory in sorted({Path(cfg["lib"]) for cfg in settings.values()}):
        pair = validate(directory)
        binaries[directory.name] = pair["binaries"]
        files[str(directory/"pair.json")] = sha(directory/"pair.json")
        files.update({str(directory/lib): digest for lib, digest in pair["binaries"].items()})
        files.update({str(NATIVE_SOURCE/path): digest for path, digest in pair["source"].items()})
    if len({b["libcutting.so"] for b in binaries.values()}) != len(binaries):
        raise ValueError("Distinct native variants must have distinct binaries")
    if {"isa", "next"} <= binaries.keys() and (
            binaries["isa"]["libpopulation.so"] != binaries["next"]["libpopulation.so"]):
        raise ValueError("The isa and next arms must use identical libpopulation.so binaries")
    return files


def launch(args, wave, tag):
    cfg = config(tag)
    def environment(variant, target, libdir):
        env = child_env(variant, target, libdir)
        for var in list(env):
            if var.startswith(("IU_B_", "IU_C_")):
                env.pop(var)
        env.update(CUTTING_LIB_DIR=str(Path(cfg["lib"]).resolve()),
                   IU_C_RUST=str(int(cfg["rust"])))
        return env

    opt = SimpleNamespace(output=args.output/tag, seconds=args.seconds)
    jobs = [(opt, wave, args.seed, n, "finish", args.cores[2*i:2*i+2])
            for i, n in enumerate(args.orders)]
    # All jobs in a wave use the same variant. Reuse the 3B launcher and
    # unmodified 4A finish code, including the external process timer.
    with patch.object(trial, "child_env", environment), ThreadPoolExecutor(len(jobs)) as workers:
        rows = list(workers.map(trial.launch, jobs))
    for r in rows:
        r["arm"] = tag
    return rows


def audit(root, jobs):
    meta = load(root/"manifest.json")
    load(root/"done.json")
    for f, digest in meta["sha256"].items():
        require(sha(Path(f)) == digest, f)
    require(sha(CHECKER) == REFERENCE, CHECKER)
    limit, names = meta["seconds"], meta["orders"]
    lines = [json.loads(l) for l in (root/"times.jsonl").read_text().splitlines()]
    expected = [(w, tag, n) for w, tag in enumerate(meta["arms"]) for n in names]
    require([(r["wave"], r["arm"], r["order"]) for r in lines] == expected, "matrix")
    for i, r in enumerate(lines):
        k = 2*(i % len(names))
        require(r["variant"] == "finish" and r["seed"] == meta["seed"]
                and list(map(int, r["cores"].split(","))) == meta["cores"][k:k+2], r)
    with ProcessPoolExecutor(jobs, initializer=use_reference, initargs=(CHECKER,)) as workers:
        cases = list(workers.map(inspect, [(root/r["arm"], r, limit) for r in lines]))
    rows, streams = [], {}
    for r, (row, events) in zip(lines, cases):
        tag, n = r["arm"], r["order"]
        row["arm"] = tag
        path = root/tag/str(meta["seed"])/"finish"/n
        tr = load(path/"trace.json")
        row["master_s"] = tr["timing"]["main"].get("master.optimize", {}).get("inclusive_s", 0)
        for field in ("native_calls", "native_evals", "duet_killed", "duet_failure"):
            row[field] = tr["stats"].get(field, 0)
        row["duet_rounds"] = tr["stats"].get("duet_rounds", 0)
        row["search14_s"] = tr["timing"]["main"].get("Native.search.14", {}).get("exclusive_s", 0)
        row["search14_calls"] = tr["timing"]["main"].get("Native.search.14", {}).get("count", 0)
        row["search12_s"] = tr["timing"]["main"].get("Native.search.12", {}).get("exclusive_s", 0)
        streams.setdefault(tag, {})[n] = events
        rows.append(row)
    with (root/"cases.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=dict.fromkeys(k for row in rows for k in row), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    result = {}
    for tag, ev in streams.items():
        cohort = [r for r in rows if r["arm"] == tag]
        out = group(cohort)
        out["hit_s"] = {str(i): pooled_hit(ev, i) for i in (85, 86, 87)}
        out["at_s"] = {}
        for t in (10, 30, 60, 90, 120, 180):
            if t > limit:
                continue
            p = [max((e for e in seq if e["s"] <= t), key=lambda e:e["s"], default=None)
                 for seq in ev.values()]
            out["at_s"][str(t)] = pool(p)["u"] if all(p) else None
        out["duet_orders"] = sum(bool(r["duet_rounds"]) for r in cohort)
        out["duet_failure"] = sum(r["duet_failure"] for r in cohort)
        out["search14_calls"] = sum(r["search14_calls"] for r in cohort)
        out["search14_s"] = math.fsum(r["search14_s"] for r in cohort)
        out["first3_max"] = max(q[0]["s"] for q in ev.values())
        out["master_share"] = math.fsum(r["master_s"] for r in cohort) / (len(cohort)*limit)
        result[tag] = out
    for tag, res in result.items():
        if "finish" in result:
            res["delta_pp"] = res["u"] - result["finish"]["u"]
            res["saved_m"] = result["finish"]["length_m"] - res["length_m"]
        print(tag, json.dumps(res), flush=True)
    (root/"audit.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--arms", nargs="+", default=["finish", "cpu", "rust", "cpu+rust"])
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--seed", type=int, default=223)
    parser.add_argument("--orders", nargs="+")
    parser.add_argument("--cores", nargs="+", type=int)
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--audit-only", action="store_true")
    args = parser.parse_args()
    if args.audit_only:
        audit(args.output, args.jobs)
        return
    settings = {tag: config(tag) for tag in args.arms}
    native_files = checked_pairs(settings)
    names = sorted(p.stem for p in Path("data/orders").glob("*.json"))
    args.orders = args.orders or names
    args.cores = args.cores or sorted(os.sched_getaffinity(0))[:2*len(args.orders)]
    if (any(not v or len(set(v)) != len(v) for v in (args.orders, args.cores, args.arms))
            or not set(args.orders) <= set(names) or len(args.cores) != 2*len(args.orders)
            or not set(args.cores) <= os.sched_getaffinity(0) or not 1 <= args.seconds <= 600
            or not 0 <= args.seed < 2**63):
        parser.error("Need unique arms, orders and two available CPUs per order")
    topo = {c: Path(f"/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list").read_text().strip()
            for c in args.cores}
    require(len(set(topo.values())) == len(topo), "distinct physical cores")
    # phase4a.inputs also lists old libraries in the source directory. They
    # are never loaded by these arms. Record the selected validated pairs.
    files = {path: digest for path, digest in inputs().items() if not path.endswith(".so")}
    files.update(native_files)
    for path in [CHECKER, *Path("phase4c").glob("*.py"), *Path("solver/src/bin/strip").glob("*.rs"),
                 Path("solver/vendor/sparrow/src/eval/sep_evaluator.rs"), Path("solver/Cargo.lock"),
                 *Path("solver/vendor/jagua-rs/src/geometry/primitives").glob("*.rs"), Path("solver/Cargo.toml")]:
        files[str(path)] = sha(path)
    require(files[str(CHECKER)] == REFERENCE, "reference")
    meta = dict(orders=args.orders, seed=args.seed, arms=args.arms, settings=settings,
                seconds=args.seconds, cores=args.cores, topology=topo, python=platform.python_version(),
                kernel=platform.release(), sha256=files)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output/"manifest.json").write_text(json.dumps(meta, indent=2)+"\n")
    start = monotonic()
    with (args.output/"times.jsonl").open("x") as log:
        for wave, tag in enumerate(args.arms):
            rows = launch(args, wave, tag)
            for r in rows:
                log.write(json.dumps(r)+"\n")
            log.flush()
            print(tag, len(rows), "max exit", max(r["exit_s"] for r in rows), flush=True)
    (args.output/"done.json").write_text(json.dumps(dict(elapsed=monotonic()-start)))
    audit(args.output, args.jobs)


if __name__ == "__main__":
    main()
