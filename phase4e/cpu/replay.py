"""Fixed style-14 work from the 11 original 45 s snapshots. Linux CPU only."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import ctypes as ct
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
from unittest.mock import patch

from order_profile.native_replay import ROOT, TIMEOUT, marker
from .build import ARMS, build
from .probe import EVENTS, METERS

KEYS = ("pose_sha256", "rng_sha256", "probes", "pairs", "profiles", "evals")


def setup(folder, libs):
    from solver.cutting import native
    meta, order, checker, mix, items, initial = marker(folder, 45)
    workers = {}
    for arm, lib in libs.items():
        with patch.object(native, "LIB", lib):
            w = workers[arm] = native.Native(order)
        w.lib.iu_e_rng.argtypes = []
        w.lib.iu_e_rng.restype = ct.c_char_p
        if arm == "profile":
            w.lib.iu_e_read.argtypes = [ct.c_void_p]
            w.lib.iu_e_read.restype = None
    n = len(items)
    data = next(iter(workers.values())).encode(items)
    poses = ct.c_double*(3*n)
    warm = poses(*(v for i, item in enumerate(items) for v in (item.lock or initial[i])))
    checked = {}

    def run(arm, seed, levels):
        from solver.cutting.model import by_size
        from solver.cutting.solver import simple_marker
        w = workers[arm]
        out, stats = poses(), (ct.c_double*16)()
        rc = w.lib.iu_search(w.ptr, n, data, warm, seed, 14, levels, TIMEOUT, out, stats)
        if rc != 1 or stats[5] or not (0 < stats[4] < TIMEOUT*1e9):
            raise ValueError((folder.name, seed, arm, "failed or timed out", rc))
        raw = bytes(out)
        if raw not in checked:
            trial = [(out[3*i], out[3*i+1], int(out[3*i+2])) for i in range(n)]
            check = checker.check(simple_marker(mix, order, items, trial), rotation="free", mix=by_size(mix))
            if not check["valid"]:
                raise ValueError((folder.name, arm, seed, check["errors"]))
            checked[raw] = check["length_mm"]
        row = dict(ns=int(stats[4]), pose_sha256=sha256(raw).hexdigest(),
                   rng_sha256=sha256(w.lib.iu_e_rng()).hexdigest(), length_mm=checked[raw],
                   **dict(zip(KEYS[2:], map(int, stats[:4]))))
        if arm == "profile":
            buf = (ct.c_uint64*(3*len(METERS)+len(EVENTS)))()
            w.lib.iu_e_read(buf)
            row["meters"] = {k: dict(calls=buf[3*i], exclusive_ns=buf[3*i+1], inclusive_ns=buf[3*i+2])
                             for i, k in enumerate(METERS)}
            row["events"] = dict(zip(EVENTS, buf[3*len(METERS):]))
            meters = row["meters"]
            if (sum(m["exclusive_ns"] for m in meters.values()) != meters["search"]["inclusive_ns"]
                    or meters["search"]["calls"] != 1 or meters["energy_eval"]["calls"] != row["evals"]
                    or row["events"]["iterations"] > levels):
                raise ValueError("Invalid scope accounting")
        return row

    return meta, run


def worker(task):
    index, cpu, folder, libs, opt = task
    os.sched_setaffinity(0, {cpu})
    if os.sched_getaffinity(0) != {cpu}:
        raise RuntimeError("CPU affinity mismatch")
    outputs = []
    for j, seed in enumerate(opt.seeds):
        # Each seed starts with a fresh table in each arm. Warm once before
        # timing. Rotate across fixtures and reverse on alternating repeats.
        meta, run = setup(folder, libs)
        names = list(libs)
        offset = (index+5*j) % len(names)
        seq = names[offset:]+names[:offset]
        rows = {arm: [] for arm in names}
        sequence = [seq if (t+index+j)%2 == 0 else seq[::-1] for t in range(-1, opt.reps)]
        for labels in sequence:
            for arm in labels:
                rows[arm].append(run(arm, seed, opt.levels))
        baseline = rows["ref"]
        times = {arm: median(row["ns"] for row in values[1:]) for arm, values in rows.items()}
        results = {}
        for arm, values in rows.items():
            mismatches = [k for k in KEYS if any(x[k] != y[k] for x, y in zip(values, baseline))]
            unstable = [k for k in KEYS if any(x[k] != values[1][k] for x in values[2:])]
            ok = not (mismatches or unstable)
            results[arm] = dict(matched=ok, mismatches=mismatches, unstable=unstable,
                                median_ns=times[arm], speedup=times["ref"]/times[arm] if ok else None,
                                warm=values[0], timed=values[1:])
        outputs.append(dict(order=folder.name, seed=seed, cpu=cpu, **meta, sequence=sequence, arms=results))
        del run
    print("replayed", folder.name, flush=True)
    return outputs


def summarize(rows):
    summary = {}
    labels = rows[0]["arms"]
    for arm in labels:
        matched = [r for r in rows if r["arms"][arm]["matched"] and r["arms"]["ref"]["matched"]]
        result = summary[arm] = dict(matched=len(matched), total=len(rows))
        if len(matched) != len(rows):
            continue
        elapsed = sum(r["arms"][arm]["median_ns"] for r in rows)
        result["seconds"] = elapsed/1e9
        result["speedup"] = sum(r["arms"]["ref"]["median_ns"] for r in rows)/elapsed
        result["median_speedup"] = median(r["arms"][arm]["speedup"] for r in rows)
        result["faster"] = sum(r["arms"][arm]["speedup"] > 1 for r in rows)
        if arm == "load" and "avx2" in labels and all(r["arms"]["avx2"]["matched"] for r in rows):
            result["vs_avx2"] = sum(r["arms"]["avx2"]["median_ns"] for r in rows)/elapsed
        if arm == "profile":
            meters = {k: Counter() for k in METERS}
            events = Counter()
            for row in rows:
                for sample in row["arms"][arm]["timed"]:
                    events.update(sample["events"])
                    for k, values in sample["meters"].items():
                        meters[k].update(values)
            total = meters["search"]["inclusive_ns"]
            for value in meters.values():
                value["exclusive_pct"] = 100*value["exclusive_ns"]/total
            result.update(meters=meters, events=events)
            if "base" in labels and all(r["arms"]["base"]["matched"] for r in rows):
                result["overhead_pct"] = 100*(elapsed/sum(r["arms"]["base"]["median_ns"] for r in rows)-1)
    return summary


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--reference", type=Path)
    cli.add_argument("--out", type=Path)
    cli.add_argument("--arms", default=",".join(ARMS))
    cli.add_argument("--seeds", default="223,317")
    cli.add_argument("--levels", type=int, default=48)
    cli.add_argument("--reps", type=int, default=3)
    cli.add_argument("--jobs", type=int, default=2, help="parallel builds")
    cli.add_argument("--workers", type=int, default=11, help="max replay processes")
    cli.add_argument("--escape", choices=["on", "off"], default="on")
    cli.add_argument("--train", type=Path, help=argparse.SUPPRESS)
    opt = cli.parse_args()
    opt.root = opt.root.resolve()
    opt.arms = opt.arms.split(",")
    opt.seeds = list(map(int, opt.seeds.split(",")))
    if (not set(opt.arms) <= ARMS.keys() or "ref" not in opt.arms
            or any(len(set(v)) != len(v) for v in (opt.arms, opt.seeds))
            or min(opt.levels, opt.reps, opt.jobs, opt.workers) < 1
            or not all(0 <= seed < 2**63 and ("pgo" not in opt.arms or seed != 941) for seed in opt.seeds)):
        cli.error("Check arms, seeds (941 reserved for PGO), levels, reps, jobs and workers")
    folders = sorted(p.parent for p in opt.root.glob("*/45.json"))
    if len(folders) != 11 or {p.name for p in folders} != {p.stem for p in (ROOT/"data/orders").glob("*.json")}:
        cli.error("Expected all 11 4D snapshots under <root>/*/45.json")
    for name in ("OMP", "OPENBLAS", "MKL", "NUMEXPR", "RAYON"):
        os.environ[name+"_NUM_THREADS"] = "1"
    os.environ.update(CUDA_VISIBLE_DEVICES="", IU_D_ESCAPE=str(int(opt.escape == "on")))
    os.environ.pop("IU_E_ESCAPE", None)
    if opt.train:
        for folder in folders:
            _, run = setup(folder, {"train": opt.train})
            run("train", 941, opt.levels)
        return
    if not opt.out or not opt.reference:
        cli.error("Need --out and --reference <native source dir at f1def0a>")
    opt.out = opt.out.resolve()
    opt.out.mkdir(parents=True, exist_ok=False)
    builds = build(opt)
    (opt.out/"builds.json").write_text(json.dumps(builds, indent=2)+"\n")
    libs = {k: opt.out/k/"libcutting.so" for k, b in builds.items() if "skipped" not in b}
    cpus = sorted(os.sched_getaffinity(0))[:min(opt.workers, len(folders))]
    tasks = [(i, cpus[i % len(cpus)], folder, libs, opt) for i, folder in enumerate(folders)]
    with ProcessPoolExecutor(len(cpus)) as pool:
        rows = [row for group in pool.map(worker, tasks) for row in group]
    summary = summarize(rows)
    skipped = {k: b["skipped"] for k, b in builds.items() if "skipped" in b}
    report = dict(reference="f1def0a", settings=vars(opt), cpus=cpus, timeout_s=TIMEOUT, style=14,
                  skipped=skipped, builds=builds, samples=rows, summary=summary)
    (opt.out/"report.json").write_text(json.dumps(report, indent=2, allow_nan=False, default=str)+"\n")
    print(json.dumps(dict(summary=summary, skipped=skipped)))
    if any(item["matched"] != len(rows) for item in summary.values()):
        raise SystemExit("Parity failure. See report.json for exact fields and cases.")


if __name__ == "__main__":
    main()
