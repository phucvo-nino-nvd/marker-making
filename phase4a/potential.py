"""Estimate scope for improving geometry and compare with the last seconds of search.

Use the audited solo reference only. Probes reuse complete solutions, so the
opportunity cost is a diagnostic, not a counterfactual benchmark.
"""
import argparse
import csv
import json
import math
from pathlib import Path

from phase3a.paired import sha
from phase3a.summarize import load
from phase3b.audit_results import require, close


def analyze(root, probes, historical):
    meta = load(root/"manifest.json")
    seed, = meta["seeds"]
    limit = meta["seconds"]
    require(meta["variants"] == ["overlap"], root)
    with (root/"cases.csv").open() as f:
        rows = {r["order"]:r for r in csv.DictReader(f)}
    names = set(meta["orders"])
    require(set(rows) == names, root)
    total = lambda key: math.fsum(float(r[key]) for r in rows.values())
    area, fabric = total("area_mm2"), total("fabric_mm2")
    gap = (fabric - area/.9)/1e6
    baseline = dict(u=100*area/fabric, gap_m2=gap)
    end = limit - min(.10*limit,3.,.72+.011*limit)
    begin = end - min(6.,.08*limit)
    ref = load(historical)
    require({Path(r["name"]).stem for r in ref["rows"]} == names, historical)
    lp, used = [], []
    for r in ref["rows"]:
        n = Path(r["name"]).stem
        width = float(rows[n]["width"])
        require(r["valid"] and close(r["area_mm2"], float(rows[n]["area_mm2"]))
                and close(r["length_mm"]*width, r["fabric_mm2"]), n)
        lp.append(width*r["lp_bound_mm"])
        used.append(r["fabric_mm2"])
    obs = dict(source=ref["source"], sha256=sha(historical), u=100*area/math.fsum(used),
               lp_u=100*area/math.fsum(lp), lp_room_m2=(math.fsum(used)-math.fsum(lp))/1e6,
               gap_m2=(math.fsum(used)-area/.90)/1e6)
    require(close(obs["lp_u"],ref["observed"]["LP_observed_U"])
            and close(obs["u"],ref["summary"]["utilization_pct"]), historical)
    per_order = {}
    for n,r in rows.items():
        path = root/str(seed)/"overlap"/n
        require(sha(path/f"{limit}.json")==r["sha256"], n)
        events = [e for e in load(path/"trace.json")["events"] if e["n"]==3 and e["s"]<=limit]
        width = float(r["width"])
        require(close(events[-1]["length_mm"], 1000*float(r["length_m"])), n)
        tail = {}
        for t in (1,3,6,9,10,15,30):
            earlier = next(e for e in reversed(events) if e["s"]<=limit-t)
            tail[str(t)] = width*(earlier["length_mm"]-events[-1]["length_mm"])/1e6
        def at(t):
            return next(e["length_mm"] for e in reversed(events) if e["s"]<=t)
        per_order[n] = dict(gap_m2=float(r["delta90_m2"]), tail_m2=tail, probes={},
                            in_window_m2=width*(at(begin)-at(end))/1e6,
                            after_window_m2=width*(at(end)-at(limit))/1e6)
    tail = {t:math.fsum(r["tail_m2"][t] for r in per_order.values()) for t in tail}
    result = {}
    for path in probes:
        data = [json.loads(line) for line in path.read_text().splitlines()]
        tag, = {x["mode"] for x in data}
        require(tag not in result and len(data)==len(names) and {x["order"] for x in data}==names, path)
        for x in data:
            n = x["order"]
            r = rows[n]
            require(x["checker"]=="original_cache_off" and x["verified"]==3 and x["seed"]==seed
                    and x["source_s"]==limit and x["budget_s"]==6 and x["sha256"]==r["sha256"]
                    and close(float(r["u"]),x["u_before"]) and x["saved_mm"]>=0, n)
            values = [x["checkpoints"][k]["saved_mm"] for k in ("1","3","6")]
            require(values==sorted(values) and close(values[-1],x["saved_mm"]), n)
            per_order[n]["probes"][tag] = {t:p["saved_mm"]*float(r["width"])/1e6
                                              for t,p in x["checkpoints"].items()}
        saves = {t:math.fsum(r["probes"][tag][t] for r in per_order.values()) for t in ("1","3","6")}
        result[tag] = dict(saved_m2=saves, u_after=100*area/(fabric-1e6*saves["6"]),
                           wins=sum(x["saved_mm"]>1e-6 for x in data),
                           verified=sum(x["verified"] for x in data))
    window = dict(begin_s=begin,end_s=end,
                  in_window_m2=math.fsum(r["in_window_m2"] for r in per_order.values()),
                  after_window_m2=math.fsum(r["after_window_m2"] for r in per_order.values()))
    return dict(baseline=baseline, historical=obs, tail_m2=tail, finish=window, probes=result, orders=per_order)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root",type=Path)
    cli.add_argument("probes",type=Path,nargs="+")
    cli.add_argument("--historical",type=Path,default=Path("docs/results/orders/summary.json"))
    args=cli.parse_args()
    print(json.dumps(analyze(args.root,args.probes,args.historical),indent=2,allow_nan=False))
