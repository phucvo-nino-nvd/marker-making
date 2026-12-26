"""Run CPU-only matched cohorts, swapping physical cores on every wave."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import time
from threading import Timer

from phase3a.paired import child_env, sha
from phase3c import MODES


def launch(job):
    args, wave, seed, order, variant, cpus = job
    target = args.output/str(seed)/variant/order
    target.mkdir(parents=True,exist_ok=False)
    env = child_env(variant,target,None)
    pair = ",".join(map(str,cpus))
    cmd = ["taskset","-c",pair,sys.executable,"-B","-m",getattr(args,"case_module","phase3b.case"),
           str(target),variant,order,str(seed),str(args.seconds)]
    with (target/"stderr.log").open("w") as log:
        start = time.monotonic()
        env["ORDER_PROFILE_REQUEST"]=str(start)
        p = subprocess.Popen(cmd,env=env,stdout=subprocess.DEVNULL,stderr=log,start_new_session=True)
        def terminate():
            if p.poll() is None:
                os.killpg(p.pid,signal.SIGKILL)
        guard = Timer(args.seconds+60,terminate)
        guard.start()
        try:
            p.wait()
            exit_s = time.monotonic()-start
        except KeyboardInterrupt:
            terminate()
            p.wait()
            raise
        finally:
            guard.cancel()
    if p.returncode:
        raise RuntimeError(f"{target}: "+(target/"stderr.log").read_text()[-1400:])
    tr=json.loads((target/"trace.json").read_bytes())
    point=tr["checkpoints"].get(str(args.seconds),{})
    if tr["cpu"]!=list(sorted(cpus)) or tr["variant"]!=variant or not point:
        raise RuntimeError(f"Missing timed triple or wrong allocation in {target}")
    return dict(seed=seed,order=order,variant=variant,wave=wave,cores=pair,exit_s=exit_s,
                first3=tr["first3_wall_s"],last=tr["last_write_s"],u=point["u"],
                gpu=tr["stats"].get("gpu_layouts",0),swaps=tr["stats"].get("pair_swaps",0))


def lane_shift(wave, cohort, width, arms, seed_index, order_index):
    # Otherwise with 11 orders and 2 simultaneous A/B cohorts the parity
    # of seed_index + order_index is pinned to the same cohort every time.
    if width > 1:
        return (wave + cohort) % arms
    return (seed_index + order_index) % arms


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output",type=Path)
    cli.add_argument("--seconds",type=int,required=True)
    cli.add_argument("--seeds",nargs="+",type=int,default=[223,317,727])
    cli.add_argument("--orders",nargs="+")
    cli.add_argument("--cores",nargs="+",type=int,default=list(range(0,16,2)))
    legacy=("pair","duet","check","both")
    cli.add_argument("--variants",nargs="+",choices=legacy+MODES,
                     default=["pair","duet","check","both"])
    args=cli.parse_args()
    names=sorted(p.stem for p in Path("data/orders").glob("*.json"))
    selected=args.orders or names
    v=args.variants
    allowed=MODES if v[0]=="base3b" else legacy
    if (len(set(v))!=len(v) or v[0]!=allowed[0] or not set(v)<=set(allowed)
            or len(v)<2 or len(set(args.seeds))!=len(args.seeds)
            or not selected or not set(selected)<=set(names) or len(set(selected))!=len(selected)
            or not 1<=args.seconds<=600):
        cli.error("Use distinct orders, seeds, variants starting with pair (3B) or base3b (3C), and 1..600 seconds.")
    cores=args.cores
    if len(cores)%(2*len(v)) or not set(cores)<=os.sched_getaffinity(0):
        cli.error("Use two CPUs per arm, one or more complete cohorts.")
    topology={c:Path(f"/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list").read_text().strip()
              for c in cores}
    if len(set(topology.values()))!=len(cores):
        cli.error("Use distinct physical cores.")
    args.output.mkdir(parents=True,exist_ok=False)
    inputs=[*Path("solver/cutting").glob("*.py"),Path("solver/target/release/strip"),
            *Path("solver/cutting/native").glob("*.so"),Path("solver/cutting/native/__init__.py"),
            *map(Path,["phase3a/paired.py","phase3a/case.py","phase3b/trial.py",
                       "phase3b/case.py","order_profile/timing.py","phase3c/__init__.py",
                       "phase3b/review.py","phase3b/audit_results.py","phase3a/summarize.py",
                       "order_profile/verify.py"])]
    meta=dict(orders=selected,variants=v,cores=cores,topology=topology,seconds=args.seconds,
              python=sys.version,kernel=platform.release(),seeds=args.seeds,
              packages={k:importlib.metadata.version(k) for k in ("numpy","orjson","shapely","highspy")},
              sha256={str(f):sha(f) for f in inputs})
    (args.output/"manifest.json").write_text(json.dumps(meta,indent=2))
    start=time.monotonic()
    width=len(cores)//(2*len(v))
    tasks=[(i,s,n) for i,s in enumerate(args.seeds) for n in selected[::1 if i%2==0 else -1]]
    with (args.output/"times.jsonl").open("w") as out, ThreadPoolExecutor(len(cores)//2) as pool:
        for wave,off in enumerate(range(0,len(tasks),width)):
            jobs=[]
            for j,(i,s,n) in enumerate(tasks[off:off+width]):
                shift=lane_shift(wave,j,width,len(v),i,selected.index(n))
                for k,tag in enumerate(v):
                    lane=2*(j*len(v)+(k+shift)%len(v))
                    jobs.append((args,wave,s,n,tag,cores[lane:lane+2]))
            rows=list(pool.map(launch,jobs))
            for r in rows:
                print(json.dumps(r),file=out,flush=True)
            print(wave, " ".join(f"{r['seed']}/{r['order']} {r['variant']} {r['u']:.4f} "
                                f"{r['exit_s']:.2f}s" for r in rows),flush=True)
    (args.output/"done.json").write_text(json.dumps(dict(elapsed=time.monotonic()-start)))


if __name__=="__main__":
    main()
