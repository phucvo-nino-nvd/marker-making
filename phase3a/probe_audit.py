"""Reconcile the warm decoder experiment against per-call CUDA traces."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from statistics import fmean, median
import sys


def audit(root):
    rows = json.loads((root/"summary.json").read_bytes())["results"]
    groups = defaultdict(dict)
    for r in rows:
        mode = str(r["mode"])
        group = groups[r["order"],r["seed"]]
        actual = sha256(Path("data/orders",r["order"]+".json").read_bytes()).hexdigest()
        if mode in group or actual!=r["input_sha256"]:
            raise ValueError("Duplicate arm or mismatched input")
        group[mode] = r
        events = [json.loads(line) for line in (root/r["trace"]).read_text().splitlines()]
        timed = [e for e in events if e["event"]=="batch" and e["call"]==2]
        if (not timed or len(timed)!=r["launches"] or
                [e["layouts"] for e in events if e["event"]=="batch" and e["call"]==1]!=[64] or
                any(e["event"]=="fallback" or e["call"] not in (1,2)
                    or str(e["mode"])!=("64" if e["call"]==1 else mode) for e in events) or
                sum(e["layouts"] for e in timed)!=r["layouts"] or
                sum(e["layouts"] for e in timed if e["call_s"]<=r["seconds"])!=r["layouts_in_time"] or
                any(e["s"]>r["seconds"] for e in r["curve"])):
            raise ValueError(r["trace"])
    modes = ["32","64","128","256","512","1024","adaptive"]
    if not groups or any(set(g)!=set(modes) or
            any(r["curve"][0]!=g["512"]["curve"][0] for r in g.values()) for g in groups.values()):
        raise ValueError("Missing modes or unpaired warm-up")
    output = dict(trials=len(rows),pairs=len(groups),total_launches=sum(r["launches"] for r in rows),
                  verified_incumbents=sum(len(r["curve"]) for r in rows),modes={})
    for mode in modes:
        group = [g[mode] for g in groups.values()]
        delta = [g[mode]["curve"][-1]["utilization_pct"]-g["512"]["curve"][-1]["utilization_pct"]
                 for g in groups.values()]
        summary = dict(layouts=sum(r["layouts"] for r in group),
                       layouts_in_time=sum(r["layouts_in_time"] for r in group),
                       mean_delta_pp=fmean(delta),wins=sum(d>1.e-7 for d in delta),
                       losses=sum(d< -1.e-7 for d in delta),
                       median_overrun_ms=1000*median(r["overrun_s"] for r in group),
                       max_overrun_ms=1000*max(r["overrun_s"] for r in group))
        output["modes"][mode] = summary
        print(mode,*(round(v,4) for v in summary.values()))
    (root/"audit.json").write_text(json.dumps(output,indent=2,allow_nan=False)+"\n")


if __name__=="__main__":
    audit(Path(sys.argv[1]))
