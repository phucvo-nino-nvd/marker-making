"""Run matched trials on two physical cores per process, including a solo reference."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import chain
import json
import os
from pathlib import Path
import platform
from time import monotonic

from phase3a.paired import sha
from phase3b.trial import launch
from solver.cutting.search4 import MODES


def inputs():
    patterns = ("solver/cutting/*.py", "solver/cutting/native/*.so",
                "solver/cutting/native/*.hpp", "solver/cutting/native/kernel.cpp",
                "solver/cutting/native/__init__.py", "solver/target/release/strip",
                "phase3a/*.py", "phase3b/*.py", "phase3c/*.py", "phase4a/*.py",
                "order_profile/*.py", "data/orders/*.json")
    return {str(f): sha(f) for f in sorted(chain.from_iterable(Path().glob(p) for p in patterns))}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--seconds", type=int, required=True)
    cli.add_argument("--seeds", type=int, nargs="+", default=[223])
    cli.add_argument("--orders", nargs="+")
    cli.add_argument("--arms", nargs="+", choices=["overlap", *MODES], default=["overlap"])
    cli.add_argument("--cores", type=int, nargs="+", default=list(range(0,16,2)))
    a = cli.parse_args()
    names = sorted(p.stem for p in Path("data/orders").glob("*.json"))
    picks = a.orders or names
    lanes = len(a.cores)//2
    width = lanes//len(a.arms)
    if (any(not xs or len(xs)!=len(set(xs)) for xs in (picks,a.seeds,a.cores,a.arms))
            or not set(picks)<=set(names) or not 1<=a.seconds<=600
            or a.arms[0]!="overlap" or any(not 0<=s<2**63 for s in a.seeds)
            or not width or len(a.cores)!=2*lanes or lanes%len(a.arms)
            or not set(a.cores)<=os.sched_getaffinity(0)):
        cli.error("Use unique inputs, overlap first, full cohorts and 1..600 seconds")
    topo = {c:Path(f"/sys/devices/system/cpu/cpu{c}/topology/thread_siblings_list").read_text().strip()
            for c in a.cores}
    if len(set(topo.values()))!=len(topo):
        cli.error("CPU pairs must use distinct physical cores")
    meta = dict(orders=picks,seeds=a.seeds,variants=a.arms,seconds=a.seconds,cores=a.cores,
                topology=topo,python=platform.python_version(),kernel=platform.release(),sha256=inputs())
    a.output.mkdir(parents=True,exist_ok=False)
    (a.output/"manifest.json").write_text(json.dumps(meta,indent=2))
    tasks=[(s,n) for i,s in enumerate(a.seeds) for n in picks[::1 if i%2==0 else -1]]
    start=monotonic()
    with ThreadPoolExecutor(lanes) as pool, (a.output/"times.jsonl").open("x") as log:
        for w,off in enumerate(range(0,len(tasks),width)):
            jobs=[]
            for i,(seed,n) in enumerate(tasks[off:off+width]):
                for j,arm in enumerate(a.arms):
                    lane=2*(i*len(a.arms)+(w+i+j)%len(a.arms))
                    jobs.append((a,w,seed,n,arm,a.cores[lane:lane+2]))
            rows=list(pool.map(launch,jobs))
            for r in rows:
                log.write(json.dumps(r)+"\n")
            log.flush()
            print(w," ".join(f"{r['seed']}/{r['order']} {r['variant']} {r['u']:.4f} "
                             f"{r['exit_s']:.2f}s" for r in rows),flush=True)
    (a.output/"done.json").write_text(json.dumps(dict(elapsed=monotonic()-start)))


if __name__=="__main__":
    main()
