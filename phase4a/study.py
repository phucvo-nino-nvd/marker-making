"""Combine two paired 180 s rounds and an optional 600 s hard-order diagnostic."""
import argparse
import json
import math
from pathlib import Path
from statistics import fmean

from phase3a.summarize import load
from phase3b.audit_results import close, require
from phase4a.confirm import experiment, summarize
from phase4a.fleet import fleet

SEEDS = (223,317,727)
HARD = ("9968", "V3207-BLUE", "228")


def paired_trials(full, repeat):
    """Two runs for each seed. The six observations do not have independent seeds."""
    require(full["orders"]==repeat["orders"] and full["seeds"]==repeat["seeds"]==list(SEEDS)
            and full["budget_s"]==repeat["budget_s"]==180, "rounds")
    x = [r["comparisons"]["finish"]["combined"] for r in (full,repeat)]
    per_seed = {}
    for seed in SEEDS:
        rows = [r["paired"][seed] for r in x]
        per_seed[seed] = dict(delta_pp=fmean(p["delta_pp"] for p in rows),
                              saved_m=fmean(p["saved_m"] for p in rows),
                              saved_m2=fmean(p["saved_m2"] for p in rows),
                              base_shift_pp=rows[1]["arms"]["overlap"]["u"]-rows[0]["arms"]["overlap"]["u"])
    orders = {}
    for name in full["orders"]:
        orders[name] = {k:fmean(r["by_order"][name][k] for r in x)
                        for k in ("base","trial","delta_pp","gap_m2","saved_m2","omit_pp")}
    arms = {}
    for arm in ("overlap","finish"):
        groups=[r["arms"][arm] for r in x]
        stats = {k:fmean(p[k] for p in groups) for k in (
            "u","length_m","delta_pp","delta90_m2","saved_m","mean_common_pp",
            "mean_layouts","mean_check_s","mean_duet_s")}
        stats.update({k:sum(g[k] for g in groups) for k in ("cases","valid","exited","written")})
        stats["latest_exit"]=max(g["last_exit"] for g in groups)
        stats["u_at"]={k:fmean(g["u_at"][k] for g in groups)
                       for k in ("10","30","60","90","120","150","180")}
        for key in ("hit85_s","hit86_s","hit87_s"):
            vals = [g[key] for g in groups]
            stats[key]=None if None in vals else fmean(vals)
        arms[arm]=stats
    avg = arms["finish"]
    require(close(avg["delta_pp"],fmean(v["delta_pp"] for v in per_seed.values()))
            and close(avg["delta90_m2"],math.fsum(v["gap_m2"] for v in orders.values())),"totals")
    return dict(by_seed=per_seed, orders=orders, arms=arms,
                saved_m2=math.fsum(r["saved_m2"] for r in orders.values()),
                wins=sum(r["wins"] for r in x), losses=sum(r["losses"] for r in x),
                omit_min_pp=min(r["omit_pp"] for r in orders.values()),
                omit_max_pp=max(r["omit_pp"] for r in orders.values()))


def hard_cases(root):
    """Compare development and confirmation seeds without substituting best-of runs."""
    paths=[root/f"hard{s}" for s in SEEDS]
    ref=load(paths[0]/"manifest.json")
    require(ref["seconds"]==600 and set(ref["orders"])==set(HARD)
            and ref["variants"]==["overlap","finish","pulse","refine"],"hard protocol")
    result={}
    for tag in ref["variants"][1:]:
        records={}
        for seed,folder in zip(SEEDS,paths):
            meta,subset=experiment(folder,tag)
            require(all(meta[k]==ref[k] for k in ("seconds","orders","variants","python","sha256"))
                    and list(subset)==[seed] and len(set(meta["topology"].values()))==24,folder)
            records.update(subset)
        group=summarize(records,tag,600)
        for arm,p in group["arms"].items():
            curves=[records[s][arm]["curve"]["u_at"] for s in SEEDS]
            p["progress_pp"]={k:fmean(d[k]-d["180"] for d in curves) for k in ("300","450","600")}
            savings=[]
            for s,d in zip(SEEDS,curves):
                area=math.fsum(r["area_mm2"] for r in records[s][arm]["rows"].values())
                savings.append(area*100*(1/d["180"]-1/d["600"])/1e6)
            p["saved_after_180_m2"]=fmean(savings)
        result[tag]=group
    return result


def run(root, hard=False):
    full,late=(fleet([root/f"{prefix}{s}" for s in SEEDS]) for prefix in ("full","late"))
    out=dict(finish=paired_trials(full,late))
    if hard:
        out["hard"]=hard_cases(root)
    return out


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--hard",action="store_true")
    args=parser.parse_args()
    print(json.dumps(run(args.root,args.hard),indent=2,allow_nan=False))
