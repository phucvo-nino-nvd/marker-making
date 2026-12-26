"""Replay fixed native work on one pinned CPU per input and compare each arm to stock."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from itertools import product
import json
from pathlib import Path
import os
import subprocess
from statistics import geometric_mean
from order_profile.native_replay import FLAGS, marker
from phase3a import energy_replay as core

DEFINES = {"scalar": [], "scan": ["-DIU_C_SCAN"], "proj": ["-DIU_C_PROJ"],
           "cpu": ["-DIU_C_CPU"], "next": ["-DIU_C_CPU", "-DIU_C_PACK"],
           "isa": ["-DIU_C_CPU", "-DIU_C_PACK", "-march=native", "-ffp-contract=off"]}


def run(task):
    idx, cpu, folder, paths, opt = task
    os.sched_setaffinity(0, {cpu})
    if os.sched_getaffinity(0) != {cpu}:
        raise RuntimeError("Wrong affinity")
    core.LEVELS = opt.levels
    case = marker(folder, opt.seconds)
    rows = []
    for j, (seed, style) in enumerate(product(opt.seeds, opt.styles)):
        key = dict(order=folder.name, cpu=cpu, checkpoint_s=opt.seconds, seed=seed, style=style)
        rows.append(core.run_sample(paths, case, key, opt.repeats, 7*idx+5*j))
    print(cpu, folder.name, "matched", sum(r["matched"] for r in rows), "/", len(rows), flush=True)
    return rows


def aggregate(rows, arms):
    result = core.aggregate(rows, arms)
    if rows:
        for arm in arms:
            result["arms"][arm]["geomean"] = geometric_mean(r["arms"][arm]["speedup"] for r in rows)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--seconds", type=int, default=30)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--seeds", type=int, nargs="+", default=[223])
    cli.add_argument("--styles", type=int, nargs="+", choices=(12,14), default=[14,12])
    cli.add_argument("--levels", type=int, default=48)
    cli.add_argument("--arms", nargs="+", choices=[k for k in DEFINES if k!="scalar"], default=["scan","proj","cpu"])
    cli.add_argument("--repeats", type=int, default=4)
    cli.add_argument("--start-cpu", type=int, default=0)
    opt = cli.parse_args()
    folders = sorted(p for p in opt.root.iterdir() if p.is_dir())
    cpus = list(range(opt.start_cpu, opt.start_cpu+len(folders)))
    if (not folders or not set(cpus) <= os.sched_getaffinity(0)
            or opt.levels < 1 or opt.repeats < 1 or not all(0 <= s < 2**63 for s in opt.seeds)
            or any(len(items) != len(set(items)) for items in (opt.seeds,opt.styles,opt.arms))):
        cli.error("Check CPU range, levels, repeats and duplicate arguments")
    for name in ("OMP","OPENBLAS","MKL","NUMEXPR","RAYON"):
        os.environ[name+"_NUM_THREADS"] = "1"
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    opt.output.mkdir(parents=True, exist_ok=False)
    compiler = os.getenv("CXX", "c++")
    arms = ["scalar", *opt.arms]
    core.ARMS, core.COMMON = DEFINES, FLAGS
    paths, hashes = core.build(opt.output.resolve()/"lib", arms, compiler)
    binaries = {k:core.sha(p.read_bytes()) for k,p in paths.items()}
    if len(set(binaries.values())) != len(arms):
        raise ValueError("Two arms have identical binaries")
    with ProcessPoolExecutor(len(folders)) as pool:
        tasks = [(i,cpu,p,paths,opt) for i,(cpu,p) in enumerate(zip(cpus,folders))]
        rows = [r for group in pool.map(run,tasks) for r in group]
    good = [r for r in rows if r["matched"] and r["feasible"]]
    excluded = [r for r in rows if r["matched"] and not r["feasible"]]
    report = dict(settings=vars(opt), flags={a:FLAGS+DEFINES[a] for a in arms},
                  compiler=subprocess.check_output([compiler,"--version"],text=True).splitlines()[0],
                  build_sha256=hashes, binaries=binaries, samples=rows,
                  n_matched=sum(r["matched"] for r in rows), summary=aggregate(good,arms),
                  by_style={s:aggregate([r for r in good if r["style"]==s], arms) for s in opt.styles},
                  infeasible=aggregate(excluded,arms))
    (opt.output/"report.json").write_text(json.dumps(report,indent=2,allow_nan=False,default=str)+"\n")
    print(json.dumps(report["summary"]), flush=True)
    if report["n_matched"] != len(rows) or not good:
        raise SystemExit("Fixed-work or result mismatch, or no feasible cases")


if __name__ == "__main__":
    main()
