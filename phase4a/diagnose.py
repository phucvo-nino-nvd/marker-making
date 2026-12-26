"""Sensitivity and common-time comparisons from previously audited publications."""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import fmean

from phase3a.paired import sha
from phase3a.summarize import load, pool
from phase3b.audit_results import pooled_hit, require, close


def evaluate(path):
    meta = load(path/"manifest.json")
    audit = load(path/"audit.json")
    names, tags, seeds, budget = (meta[k] for k in ("orders","variants","seeds","seconds"))
    with (path/"cases.csv").open() as f:
        rows = {(int(r["seed"]),r["order"],r["arm"]):r for r in csv.DictReader(f)}
    require(len(rows)*3 == audit["verified"] == 3*len(names)*len(tags)*len(seeds), path)
    curves = {}
    for seed in seeds:
        timing = {}
        traces = {tag:{} for tag in tags}
        for n in names:
            for tag in tags:
                folder = path/str(seed)/tag/n
                tr = load(folder/"trace.json")
                row = rows[seed,n,tag]
                require(sha(folder/f"{budget}.json")==row["sha256"],folder)
                events = [e for e in tr["events"] if e["n"]==3 and e["s"]<=budget]
                require(close(events[-1]["u"],float(row["u"])),folder)
                traces[tag][n] = events
                timing[tag,n] = tr["solver_deadline_s"]
        common = min(timing.values())
        marks = sorted({t for t in (5,10,15,30,45,60,90,120,150,180,300,450,600,common,budget) if t<=budget})
        by_tag = {}
        for tag in tags:
            curve = {}
            for t in marks:
                last = [next((e for e in reversed(events) if e["s"]<=t),None)
                        for events in traces[tag].values()]
                if all(last):
                    curve[str(t)] = pool(last)["u"]
            require(close(curve[str(budget)],audit["arms"][tag]["by_seed"][str(seed)]["u"]),tag)
            by_tag[tag] = dict(u_at=curve, hit85_s=pooled_hit(traces[tag],85),
                               hit86_s=pooled_hit(traces[tag],86),
                               hit87_s=pooled_hit(traces[tag],87), hit90_s=pooled_hit(traces[tag],90))
        for tag in tags:
            for k in ("common","end"):
                t = str(common if k=="common" else budget)
                if all(t in x["u_at"] for x in by_tag.values()):
                    by_tag[tag][k+"_pp"] = by_tag[tag]["u_at"][t]-by_tag[tags[0]]["u_at"][t]
        curves[str(seed)] = dict(common_s=common, modes=by_tag)
    analysis = {}
    for tag in tags:
        metrics = audit["arms"][tag]["by_seed"]
        by_order = {}
        for n in names:
            def gain(s,field):
                return float(rows[s,n,tags[0]][field])-float(rows[s,n,tag][field])
            width = float(rows[seeds[0],n,tag]["width"])
            delta = [-gain(s,"u") for s in seeds]
            by_order[n] = dict(avg_u=fmean(float(rows[s,n,tag]["u"]) for s in seeds),
                               delta_pp=fmean(delta),wins=sum(x>1e-7 for x in delta),
                               losses=sum(x< -1e-7 for x in delta),
                               saved_m=fmean(gain(s,"length_m") for s in seeds),
                               saved_m2=fmean(gain(s,"fabric_mm2") for s in seeds)/1e6,
                               width_mm=width,
                               gap_m2=fmean(float(rows[s,n,tag]["delta90_m2"]) for s in seeds),
                               omit_pp=fmean(x["omit"][n] for x in metrics.values()) if len(names)>1 else None)
        require(close(math.fsum(r["saved_m"] for r in by_order.values()),
                      audit["arms"][tag]["mean"]["saved_m"]),tag)
        hits = [x["hit_s"] for x in metrics.values()]
        analysis[tag]=dict(by_order=by_order,
                           mean_common_pp=fmean(x["modes"][tag]["common_pp"] for x in curves.values())
                           if all("common_pp" in x["modes"][tag] for x in curves.values()) else None,
                           baseline_hits=hits, saved_m2=math.fsum(r["saved_m2"] for r in by_order.values()))
    result=dict(curves=curves, analysis=analysis)
    (path/"diagnostics.json").write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    return result


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root",type=Path)
    args=cli.parse_args()
    for name,row in evaluate(args.root)["analysis"].items():
        print(name,"common delta",row["mean_common_pp"],"m2",row["saved_m2"])
