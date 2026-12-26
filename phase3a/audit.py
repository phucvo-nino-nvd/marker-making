"""Cross-check saved final scores, then derive secondary time-to-U from traces."""
import argparse
import csv
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import fmean, median

from solver.cutting.checker import aggregate


def pool_time(events, goal):
    current = {}
    for t, name, e in sorted((e["s"], n, e) for n, rows in events.items() for e in rows):
        current[name] = e
        if len(current) < len(events):
            continue
        u = 100*math.fsum(r["area_mm2"] for r in current.values())/math.fsum(
            r["fabric_mm2"] for r in current.values())
        if u >= goal-1e-8:
            return t
    return None


def audit(folder):
    report = json.loads((folder/"summary.json").read_text())
    base, trial = report["variants"]
    budget = report["budget"]
    rows, seeds = [], []
    for seed, groups in report["results"].items():
        target = groups["all"]["marks"][str(budget)]
        times = {}
        for tag in (base,trial):
            cases = [r for r in report["cases"] if r["tag"]==tag and r["seed"]==int(seed)]
            if sorted(c["name"] for c in cases)!=sorted(report["orders"]):
                raise ValueError("Incomplete order set")
            totals = aggregate([c["check"] for c in cases])
            if (totals["invalid_count"] or abs(totals["utilization_pct"]-target[tag]["u"])>1e-9
                    or abs(totals["length_mm"]/1000-target[tag]["length_m"])>1e-7):
                raise ValueError("Pooled result disagrees with checker.aggregate")
            events = {}
            for c in cases:
                name = c["name"]
                directory = folder/seed/tag/name
                checked = c["check"]
                if (checked["verified"]!=3 or checked["ready_s"]>budget
                        or checked["sha256"]!=sha256((directory/f"{budget}.json").read_bytes()).hexdigest()):
                    raise ValueError(f"Unverified or altered snapshot: {directory}")
                tr = json.loads((directory/"trace.json").read_bytes())
                events[name] = [e for e in tr["events"] if e["n"]==3 and e["s"]<=budget]
                if (not events[name] or abs(events[name][-1]["u"]-checked["utilization_pct"])>1e-8):
                    raise ValueError(f"Result changed: {directory}")
                rows.append(dict(seed=seed,tag=tag,order=name,verified=checked["verified"],
                                 u=checked["utilization_pct"],length_m=checked["length_mm"]/1000,
                                 ready_s=checked["ready_s"],first3_s=c["first3"],exit_s=c["exit"],
                                 **c["metrics"]))
            times[tag] = pool_time(events,target[base]["u"])
        hits = list(groups["all"]["orders"].values())
        matched = [c["baseline_hit"]-c["trial_hit"] for c in hits if c["trial_hit"] is not None]
        seeds.append(dict(seed=seed,base=target[base]["u"],trial=target[trial]["u"],
                          delta_pp=target["delta_pp"],saved_m=target["saved_m"],
                          no_dev3_pp=groups["main"]["marks"][str(budget)]["delta_pp"] if groups["main"] else None,
                          wins=target["wins"],losses=target["losses"],pool_hit_s=times,
                          hit_orders=len(matched),hit_median_s_saved=median(matched) if matched else None))
    metrics = dict(budget_s=budget,variants=[base,trial],verified=sum(r["verified"] for r in rows),
                   mean_base=fmean(s["base"] for s in seeds),mean_trial=fmean(s["trial"] for s in seeds),
                   mean_delta_pp=fmean(s["delta_pp"] for s in seeds),
                   mean_saved_m=fmean(s["saved_m"] for s in seeds),
                   note="Time-to-U uses intermediate trace events. Only the final checkpoint was audited. "
                        "Metrics and exit time cover full sessions, including work after the cutoff.",
                   seeds=seeds)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with (folder/"cases.csv").open("w",newline="") as f:
        w = csv.DictWriter(f,fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    (folder/"audit.json").write_text(json.dumps(metrics,indent=2,allow_nan=False)+"\n")
    print(folder,metrics["verified"],"verified",round(metrics["mean_delta_pp"],5),"pp")


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("runs",type=Path,nargs="+")
    for directory in cli.parse_args().runs:
        audit(directory)
