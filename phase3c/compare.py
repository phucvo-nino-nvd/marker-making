"""Quality, sensitivity and work measurements for a reviewed 3C comparison.

Operates on the compact result files only. Run phase3b.review first to validate
the original geometry, scores, time, affinities and snapshots.
"""
import argparse
import json
from math import fsum, isclose
from pathlib import Path
from statistics import fmean


def read(path):
    return json.loads(path.read_bytes())


def delta(rows, ref, arm, names, seeds):
    """Average of paired pooled-utilization differences, one pool per seed."""
    def pooled(s, tag):
        checked = [rows[s, tag, n]["check"] for n in names]
        return 100 * fsum(c["area_mm2"] for c in checked) / fsum(c["fabric_mm2"] for c in checked)
    return fmean(pooled(s, arm) - pooled(s, ref) for s in seeds)


def describe(rows, tag, budget):
    group = [r for r in rows.values() if r["tag"] == tag]
    def total(key):
        return fsum(r["metrics"].get(key, 0) for r in group)
    return dict(runs=len(group), in_time=sum(r["exit"] <= budget for r in group),
                latest_exit=max(r["exit"] for r in group),
                check_ms=1000*total("check_s")/total("checks"),
                overlap_ms_per_check=1000*total("overlap_s")/total("checks"),
                peak_python_mib=max(r["rss_mib"] for r in group),
                **{k:total(k) for k in (
                    "checks", "check_s", "overlap_s", "overlap_early", "overlap_fallback",
                    "duet_rounds", "duet_reap_pending", "duet_failure", "plan_final_clipped",
                    "sched_switches", "sched_final_current", "sched_final_refresh",
                    "sched_final_pending", "sched_final_saved_mm")})


def compare(folder, arm):
    meta = read(folder/"manifest.json")
    report = read(folder/("vs_" + arm)/"summary.json")
    audit = read(folder/"audit.json")
    names, seeds, budget = meta["orders"], meta["seeds"], meta["seconds"]
    ref = "base3b"
    if (arm not in meta["variants"][1:] or meta["variants"][0] != ref
            or report["variants"] != [ref, arm] or audit["budget_s"] != budget):
        raise ValueError("Expected a 3C comparison against 3B")
    rows = {}
    for r in report["cases"]:
        c = r["check"]
        key = r["seed"], r["tag"], r["name"]
        if (key in rows or not c["valid"] or c["verified"] != 3
                or c["ready_s"] > budget or r["budget"] != budget):
            raise ValueError(key)
        rows[key] = r
    if len(rows) != 2 * len(names) * len(seeds):
        raise ValueError("Incomplete comparison")
    diff = delta(rows, ref, arm, names, seeds)
    if not isclose(diff, audit["overall"][arm]["mean_delta_pp"], abs_tol=1.e-9):
        raise ValueError("Aggregate differs from audit")
    loo = {n:delta(rows, ref, arm, [m for m in names if m != n], seeds)
           for n in names if len(names) > 1}
    by_order = {}
    for n in names:
        saved = [(rows[s, ref, n]["check"]["length_mm"] -
                  rows[s, arm, n]["check"]["length_mm"])/1000 for s in seeds]
        gain = [rows[s, arm, n]["check"]["utilization_pct"] -
                rows[s, ref, n]["check"]["utilization_pct"] for s in seeds]
        by_order[n] = dict(saved_m=fmean(saved), better=sum(x>1e-7 for x in gain),
                           worse=sum(x< -1e-7 for x in gain))
    for key, field in (("better", "wins"), ("worse", "losses")):
        if sum(x[key] for x in by_order.values()) != audit["overall"][arm][field]:
            raise ValueError("Win/loss breakdown differs from audit")
    return dict(summary=audit["overall"][arm], seconds=budget, seeds=seeds,
                by_seed=audit["comparisons"][arm], by_order=by_order,
                exclude_one_delta_pp=loo, control=describe(rows, ref, budget),
                trial=describe(rows, arm, budget))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    arms = read(args.folder/"manifest.json")["variants"][1:]
    results = {arm:compare(args.folder, arm) for arm in arms}
    encoded = json.dumps(results, indent=2, allow_nan=False) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(encoded)
    else:
        print(encoded, end="")


if __name__ == "__main__":
    main()
