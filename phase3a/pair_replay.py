"""Time equal pairs of native constructions and verified marker updates.

Isolate the inner loop by omitting the IP refresh, cross-size transfer and
publication while processing a deterministic list of first-attempt mixes.
Use exactly the production quick-start and checker to prime the session.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import os
from time import perf_counter
import orjson
from solver.cutting.explore import Portfolio
from solver.cutting.planner import Planner, master
from solver.cutting.solver import Session


def run(data, seed, pair, limit):
    s = Session(dict(input=orjson.loads(data), seed=seed, seconds=120,
                     task="order", rotation="free", device="cpu", profile_pair=pair))
    p = Planner(s)
    for mix in p.units:
        p.quick(mix, [0])
    p.alternatives()
    if len(s.accepted) != 3:
        raise ValueError("Expected three initial alternatives")
    mixes = master.proposed_mixes(s.order, 12, p.rng)[:limit]
    # Measure only Portfolio.batch + Planner.geometry/update and the checks
    # they require. The isolated planner is discarded after this loop.
    p.refresh = lambda: None
    p.transfer_from = lambda *args: None
    before = s.stats.copy()
    with Portfolio(s) as search:
        if not search.workers:
            raise RuntimeError("Native geometry is required")
        start = perf_counter()
        for mix in mixes:
            p.geometry(search, mix)
        elapsed = perf_counter() - start
    stats = s.stats - before
    if s.left() < 1 or stats["native_calls"] != 2 * len(mixes):
        raise RuntimeError("Truncated work")
    outcome = [(mix, p.cols[mix].poses if mix in p.cols else None) for mix in mixes]
    work = {k:stats[k] for k in ("native_calls","native_probes","native_pairs","native_evals","native_infeasible")}
    return dict(seconds=elapsed, work=work, mixes=len(mixes),
                pose_sha256=sha256(orjson.dumps(outcome)).hexdigest(),
                checked=stats["improved"] + stats["invalid"], invalid=stats["invalid"],
                swaps=stats["pair_swaps"], wait_us=stats["pair_wait_us"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--seeds", type=int, nargs="+", default=[223,317])
    cli.add_argument("--limit", type=int, default=20)
    cli.add_argument("--orders", nargs="+")
    args = cli.parse_args()
    if args.output.exists() or args.limit<1 or len(os.sched_getaffinity(0))!=2:
        cli.error("Use a new file, two pinned physical cores and a positive limit")
    rows = []
    for j,seed in enumerate(args.seeds):
        for i,path in enumerate(sorted(Path("data/orders").glob("*.json"))):
            if args.orders and path.stem not in args.orders:
                continue
            data = path.read_bytes()
            sides = ("base","pair")[::1 if (i+j)%2==0 else -1]
            both = {k:run(data,seed,k=="pair",args.limit) for k in sides}
            matched = all(both["base"][k]==both["pair"][k] for k in ("pose_sha256","work"))
            row = dict(order=path.stem,seed=seed,input_sha256=sha256(data).hexdigest(),
                       first=sides[0],matched=matched,**both)
            rows.append(row)
            print(path.stem,seed,matched,*(round(both[k]["seconds"],3) for k in ("base","pair")),flush=True)
    good = [r for r in rows if r["matched"] and r["base"]["mixes"]]
    if not good:
        raise ValueError("No matched native work")
    totals = {k:{f:sum(r[k][f] for r in good) for f in
                  ("seconds","mixes","checked","invalid","swaps","wait_us")} for k in ("base","pair")}
    summary = dict(affinity=sorted(os.sched_getaffinity(0)), matched=len(good),
                   speedup=totals["base"]["seconds"]/totals["pair"]["seconds"], totals=totals)
    args.output.write_text(json.dumps(dict(summary=summary, rows=rows),indent=2))
    print(summary)
    if any(not r["matched"] for r in rows):
        raise SystemExit(1)


if __name__=="__main__":
    main()
