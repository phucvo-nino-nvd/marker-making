"""Pinned paired trials. Every solver gets a new process and two physical cores."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time


def child_env(variant, dest, libdir):
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
               MKL_NUM_THREADS="1", NUMEXPR_NUM_THREADS="1", RAYON_NUM_THREADS="2")
    env.pop("CUTTING_LIB_DIR", None)
    if variant in ("energy", "combined"):
        if not libdir:
            raise ValueError("Specify the tested candidate library directory")
        env["CUTTING_LIB_DIR"] = str(libdir.resolve())
    if variant.startswith("gpu-"):
        from solver.cutting.device import configured
        if not configured():
            raise ValueError("Select and authorize one local GPU first")
        env.update(IU_CUDA_BATCH=variant[4:], IU_CUDA_TRACE=str((dest/"cuda.jsonl").resolve()))
    else:
        env["CUDA_VISIBLE_DEVICES"] = ""
        for name in ("IU_CUDA", "IU_CUDA_UUID", "IU_CUDA_BATCH", "IU_CUDA_TRACE"):
            env.pop(name,None)
    return env


def launch(task, args):
    seed, order, variant, pair = task
    dest = args.output / str(seed) / variant / order
    dest.mkdir(parents=True, exist_ok=False)
    env = child_env(variant, dest, args.libdir)
    cmd = ["taskset", "-c", pair, sys.executable, "-B", "-m", "phase3a.case",
           str(dest), variant, order, str(seed), str(args.seconds)]
    with (dest / "stderr.log").open("w") as log:
        started = time.monotonic()
        env["ORDER_PROFILE_REQUEST"] = str(started)
        proc = subprocess.run(cmd, env=env, stderr=log, stdout=subprocess.DEVNULL)
        exited = time.monotonic() - started
    if proc.returncode:
        raise RuntimeError(str(dest) + ": " + (dest/"stderr.log").read_text()[-800:])
    row = json.loads((dest/"trace.json").read_bytes())
    point = row["checkpoints"].get(str(args.seconds), {})
    return dict(seed=seed, order=order, variant=variant, cores=pair, exit_s=exited,
                u=point.get("u"), first3=row["first3_wall_s"], last=row["last_write_s"],
                gpu=row["stats"].get("gpu_layouts",0), swaps=row["stats"].get("pair_swaps",0))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--seconds",type=int,default=15)
    parser.add_argument("--seeds",type=int,nargs="+",default=[223])
    parser.add_argument("--candidate",default="pair",
                        choices=["pair","aa","energy","combined",
                                 *("gpu-"+s for s in ("32","64","128","256","512","1024","adaptive"))])
    parser.add_argument("--orders",nargs="+")
    parser.add_argument("--reference", choices=["base","gpu-512"], default="base",
                        help="gpu-512 runs both GPU arms serially on the same two cores")
    parser.add_argument("--cores",type=int,nargs="+",default=[0,2,4,6])
    parser.add_argument("--libdir",type=Path)
    args = parser.parse_args()
    names = sorted(f.stem for f in Path("data/orders").glob("*.json"))
    selected = args.orders or names
    if len(set(selected)) != len(selected) or not set(selected) <= set(names):
        parser.error("Select distinct names in data/orders")
    cpus = args.cores
    serial = args.reference == "gpu-512"
    if serial and (not args.candidate.startswith("gpu-") or args.candidate==args.reference):
        parser.error("Compare gpu-512 to another CUDA batch")
    if not 1 <= args.seconds <= 600 or not set(cpus)<=os.sched_getaffinity(0):
        parser.error("Use 1..600 seconds and allowed CPUs")
    if (len(cpus)!=2 if serial else len(cpus)%4):
        parser.error("Use two cores for serial GPU, four per concurrent pair otherwise")
    physical = {Path(f"/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list").read_text() for c in cpus}
    if len(physical)!=len(cpus) or (not serial and args.candidate.startswith("gpu-") and len(cpus)!=4):
        parser.error("Use distinct physical cores and at most one concurrent GPU job")
    args.output.mkdir(parents=True,exist_ok=False)
    files = [*Path("solver/cutting").glob("*.py"), *Path("solver/cutting/native").glob("*.so"),
             *Path("solver/cutting/native").glob("*.hpp"), Path("solver/target/release/strip"),
             Path("phase3a/paired.py"),Path("phase3a/case.py"),Path("order_profile/timing.py")]
    meta = dict(orders=selected, seconds=args.seconds, seeds=args.seeds, cores=cpus,
                variants=[args.reference,args.candidate], python=sys.version, kernel=platform.release(),
                packages={q:importlib.metadata.version(q) for q in ("numpy","orjson","shapely","highspy")},
                sha256={str(p):sha(p) for p in files})
    if args.libdir:
        meta["candidate_so"] = sha(args.libdir/"libcutting.so")
        if sha(args.libdir/"libpopulation.so") != sha(Path("solver/cutting/native/libpopulation.so")):
            parser.error("Population library differs from the control")
    (args.output / "manifest.json").write_text(json.dumps(meta,indent=2))
    lanes = 1 if serial else len(cpus)//4
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=1 if serial else lanes*2) as pool, (args.output/"times.jsonl").open("w") as table:
        for rep,seed in enumerate(args.seeds):
            orders = selected[::1 if rep%2==0 else -1]
            for offset in range(0,len(orders),lanes):
                jobs = []
                for i,order in enumerate(orders[offset:offset+lanes]):
                    tags = meta["variants"]
                    if serial and (selected.index(order)+rep)%2:
                        tags = tags[::-1]
                    for k,tag in enumerate(tags):
                        lane = 0 if serial else 4*i + 2*((k + selected.index(order) + rep)%2)
                        pair = ",".join(map(str,cpus[lane:lane+2]))
                        jobs.append((seed,order,tag,pair))
                for row in pool.map(lambda t:launch(t,args),jobs):
                    print(json.dumps(row),file=table,flush=True)
                    print(row["seed"],row["order"],row["variant"],row["u"],row["swaps"],row["gpu"],flush=True)
    (args.output / "done.json").write_text(json.dumps({"elapsed":time.monotonic()-started}))


if __name__=="__main__":
    main()
