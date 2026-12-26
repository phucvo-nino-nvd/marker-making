"""Audit timed triples independently. Retain time-to-quality, wall and phase costs."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import math
from pathlib import Path
from statistics import median, fmean


def load(p):
    return json.loads(p.read_bytes())


def p95(xs):
    return sorted(xs)[math.ceil(.95*len(xs))-1] if xs else None


def pool(points):
    return dict(u=100*math.fsum(p["area_mm2"] for p in points) /
                math.fsum(p["fabric_mm2"] for p in points),
                length_m=math.fsum(p["length_mm"] for p in points)/1000)


def inspect(args, *, hybrid=False):
    from order_profile.verify import _case
    root, seed, name, tag, budget, exit_s = args
    path = root / str(seed) / tag / name
    trace = load(path / "trace.json")
    if trace["seed"]!=seed or trace["budget_s"]!=budget:
        raise ValueError(f"Mismatched trace {path}")
    check, = _case(path, [budget], True)
    if not check["valid"]:
        raise ValueError(f"Invalid triple at {path}: {check['errors']}")
    events = [e for e in trace["events"] if e["s"] <= budget and e["n"]==3]
    if not events or events[-1] != trace["checkpoints"][str(budget)]:
        raise ValueError(f"Publication mismatch {path}")
    if any(a["u"] > b["u"] + 1.e-8 for a,b in zip(events,events[1:])):
        raise ValueError(f"Non-monotonic result {path}")
    stats = trace["stats"]
    if stats.get("gpu_layouts",0) and not (tag.startswith("gpu-") or hybrid):
        raise ValueError(f"Unexpected GPU usage {path}")
    main = trace["timing"]["main"]
    w = trace["timing"]["workers"]
    def tm(phase):
        return main.get(phase,{}).get("inclusive_s",0.)
    op = dict(check_s=tm("Checker.check"), overlap_s=tm("checker.overlap"),
              checks=main["Checker.check"]["count"], batch=main["Portfolio.batch"]["count"],
              future_result_s=tm("Future.result"), master_s=tm("master.optimize"),
              duet_s=tm("Duet.play"), duet_max_s=main.get("Duet.play",{}).get("max_s",0.),
              main_native_12_14_s=tm("Native.search.12")+tm("Native.search.14"),
              worker_population=w.get("Population.search",{}).get("inclusive_s",0.),
              **{k:stats.get(k,0) for k in ("pair_opportunities","pair_swaps","pair_ready",
                "pair_wait_us","pair_timeouts","layouts","gpu_layouts","population_cpu_layouts",
                "population_acquired","population_cuda_failure","population_device_busy",
                "population_device_unavailable","population_cuda_launches","population_calls",
                "population_setup_s","population_seconds","population_cuda_batch_s","duet_rounds")})
    batchlog = path/"cuda.jsonl"
    fallback = {}
    if tag.startswith("gpu-"):
        records = [json.loads(s) for s in batchlog.read_text().splitlines()] if batchlog.exists() else []
        batches = [b for b in records if b.get("event")=="batch"]
        calls = [b for b in records if b.get("event")=="search"]
        fallback = dict(Counter(b["reason"] for b in records if b.get("event")=="fallback"))
        if (any(str(b["mode"])!=tag[4:] for b in records)
                or stats.get("population_cuda_trace_errors",0)
                or len(calls)!=op["population_calls"]
                or len(batches)!=op["population_cuda_launches"]
                or sum(b["layouts"] for b in batches)!=op["gpu_layouts"]):
            raise ValueError(f"Incomplete or inconsistent CUDA telemetry at {path}")
        op["cuda_search_overrun_s"] = sum(b["overrun_s"] for b in calls)
        op["cuda_batch_overrun_s"] = sum(b["overrun_s"] for b in batches)
        op["batch_p95_ms"] = 1000*(p95([b["batch_s"] for b in batches]) or 0)
        op["overrun_p95_ms"] = 1000*(p95([b["overrun_s"] for b in batches]) or 0)
    return dict(tag=tag, seed=seed, name=name, budget=budget, check=check, events=events,
                first3=trace["first3_wall_s"], last_write=trace["last_write_s"],
                startup=trace["startup_s"], exit=exit_s, metrics=op, warnings=trace["warnings"],
                fallback=fallback)


def compare(runs, variants, names, budget):
    base, trial = variants
    result = {}
    pairs = {}
    for t in sorted({x for x in (5,10,15,30,60,120,budget) if x<=budget}):
        pair = {k:{n:next((e for e in reversed(runs[k,n]["events"]) if e["s"]<=t), None)
                   for n in names} for k in variants}
        if not all(p for side in pair.values() for p in side.values()):
            continue
        both = {k:pool(pair[k].values()) for k in variants}
        diff = {n:pair[trial][n]["u"]-pair[base][n]["u"] for n in names}
        both.update(delta_pp=both[trial]["u"]-both[base]["u"],
                    saved_m=both[base]["length_m"]-both[trial]["length_m"],
                    wins=sum(x>1.e-7 for x in diff.values()), losses=sum(x< -1.e-7 for x in diff.values()))
        result[str(t)] = both
        if t == budget:
            for n in names:
                target = pair[base][n]["u"]
                def hit(k):
                    return next((e["s"] for e in runs[k,n]["events"] if e["u"] >= target-1.e-8),None)
                pairs[n] = dict(delta_pp=diff[n], baseline_target=target,
                                baseline_hit=hit(base),trial_hit=hit(trial))
    return dict(marks=result,orders=pairs)


def summarize(root, jobs=2):
    meta = load(root/"manifest.json")
    clock = load(root/"done.json")
    times = [json.loads(t) for t in (root/"times.jsonl").read_text().splitlines()]
    tags, seeds, names = meta["variants"],meta["seeds"],meta["orders"]
    budget = meta["seconds"]
    exits = {(x["seed"],x["order"],x["variant"]):x["exit_s"] for x in times}
    if len(exits) != len(times) or len(times)!=len(tags)*len(seeds)*len(names):
        raise ValueError("Incomplete trial matrix")
    code = Path("solver/cutting/checker.py").read_bytes()
    if hashlib.sha256(code).hexdigest()!=meta["sha256"]["solver/cutting/checker.py"]:
        raise ValueError("Checker differs from the one in the experiment")
    with ProcessPoolExecutor(jobs) as workers:
        cases = list(workers.map(inspect,[(root,s,n,v,budget,e) for (s,n,v),e in exits.items()]))
    summary = dict(**clock,verified=sum(r["check"]["verified"] for r in cases),
                   variants=tags,orders=names,budget=budget,results={},stats={})
    for s in seeds:
        runs = {(x["tag"],x["name"]):x for x in cases if x["seed"]==s}
        subset = [n for n in names if n!="dev3-105-pcs"]
        summary["results"][str(s)] = dict(all=compare(runs,tags,names,budget),
            main=compare(runs,tags,subset,budget) if subset else None)
        gpu = [v for v in tags if v.startswith("gpu-")]
        active = [n for n in names if gpu and all(runs[v,n]["metrics"]["gpu_layouts"] for v in gpu)]
        if active:
            summary["results"][str(s)]["cuda_active"] = compare(runs,tags,active,budget)
    for tag in tags:
        group = [r for r in cases if r["tag"]==tag]
        total = {k:sum(x["metrics"].get(k,0) for x in group)
                 for k in sorted(set().union(*(r["metrics"] for r in group))) if "p95" not in k and "_max" not in k}
        out = dict(total=total, cases=len(group),
                   gpu_active=sum(r["metrics"]["gpu_layouts"]>0 for r in group))
        for field in ("startup","first3","last_write","exit"):
            xs = [x[field] for x in group]
            out[field] = dict(median=median(xs), p95=p95(xs), maximum=max(xs))
        summary["stats"][tag] = out
    final = [r["all"]["marks"][str(budget)] for r in summary["results"].values()]
    summary["mean_delta_pp"] = fmean(m["delta_pp"] for m in final)
    summary["mean_saved_m"] = fmean(m["saved_m"] for m in final)
    for case in cases:
        del case["events"]
    summary["cases"] = cases
    (root/"summary.json").write_text(json.dumps(summary,indent=2,allow_nan=False)+"\n")
    print(root, summary["verified"],"verified", [round(m["delta_pp"],5) for m in final],
          f"mean {summary['mean_delta_pp']:+.5f} pp, {summary['mean_saved_m']:+.3f} m")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir",type=Path)
    parser.add_argument("--jobs",type=int,default=2)
    args=parser.parse_args()
    summarize(args.run_dir,args.jobs)
