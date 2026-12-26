"""Summarize diagnostic waves, including incomplete CUDA service and late jobs."""
import argparse
from collections import Counter
import csv
import json
from math import fsum
from pathlib import Path
from statistics import fmean

from phase4c.study import load, require, summarize
from phase4e.campaign import config, counters


def screen(root):
    m = load(root/"manifest.json")
    require(len(m["orders"]) == 11 and len(m["cores"]) == 22, root)
    study, _ = summarize(root, True, hybrid=True)
    require(study == load(root/"study.json")["runs"][root.name], root)
    check = load(root/"counters.json")
    require(check == counters(root), root)
    with (root/"cases.csv").open(newline="") as f:
        cases = list(csv.DictReader(f))
    out = {}
    for tag in m["arms"]:
        cfg = config(tag)
        row = study["arms"][tag]
        require(row["verified"] == 33 and row["cpus"] == 22, tag)
        work = row["main_exclusive"]
        data = dict(u=row["u"], length_m=row["length_m"], on_time=row["on_time"],
                    verified=row["verified"], exit_max_s=row["exit_max_s"],
                    search14_calls=work["calls14"], search14_s=row["main_native14_s"],
                    native_evals=sum(int(r["native_evals"]) for r in cases if r["arm"] == tag))
        totals = Counter()
        for order in check[tag].values():
            totals.update({k:v for k,v in order.items() if k.startswith("e_")})
        data["counters"] = dict(totals)
        if cfg["gpu"]:
            control = "+".join("pack" if t in ("pop","place","both") else t for t in tag.split("+"))
            require(control in m["arms"], "Missing matching CPU PACK arm")
            ds = [load(p/"dispatch.json") for p in (root/tag/str(m["seed"])/"finish").iterdir()]
            lease = [d["lease"] for d in ds]
            pop = [d["population"] for d in ds]
            placed = [d["placement"] for d in ds]
            data["gpu"] = dict(
                control=control, delta_pp=row["u"]-study["arms"][control]["u"],
                coverage=sum(d["requested_ok"] for d in ds),
                actual=dict(Counter(d["actual"] for d in ds)),
                reasons=dict(Counter(reason for d in ds for reason in d["reasons"])),
                windows=sum(x["acquired"] for x in lease), busy=sum(x["busy"] for x in lease),
                lease_s=fsum((b-a)*1e-9 for x in lease for a,b in x["windows"]),
                probe_s=fsum(x["probe_s"] for x in lease),
                layout_count=sum(x["layouts"] for x in pop),
                population_launches=sum(x["launches"] for x in pop),
                unavailable=sum(x["unavailable"] for x in pop),
                placements=sum(x["success"] for x in placed),
                fallbacks=sum(x["fallback"] for x in placed),
                transfer_bytes=sum(x["h2d_bytes"]+x["d2h_bytes"] for x in placed))
        out[tag] = data
    return dict(seconds=m["seconds"], seed=m["seed"], arms=out)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("roots", nargs="+", type=Path)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    rows = [screen(p) for p in args.roots]
    require(len({x["seconds"] for x in rows}) == 1, "Mixed budgets")
    tags = sorted(set().union(*(r["arms"] for r in rows)))
    summary = {}
    for tag in tags:
        trials = [x for x in rows if tag in x["arms"]]
        seeds = [x["seed"] for x in trials]
        require(len(set(seeds)) == len(seeds), "Repeated seed for "+tag)
        arms = [x["arms"][tag] for x in trials]
        row = dict(seeds=seeds, u=fmean(x["u"] for x in arms),
                   verified=sum(x["verified"] for x in arms), on_time=sum(x["on_time"] for x in arms))
        for control in ("finish","escape"):
            if all(control in x["arms"] for x in trials):
                paired = [x["arms"][tag]["u"]-x["arms"][control]["u"] for x in trials]
                row["vs_"+control] = dict(delta_pp=fmean(paired), wins=sum(p > 1e-8 for p in paired))
        if "gpu" in arms[0]:
            row["gpu"] = dict(vs_pack_pp=fmean(x["gpu"]["delta_pp"] for x in arms),
                              coverage=sum(x["gpu"]["coverage"] for x in arms),
                              requested=11*len(arms), unavailable=sum(x["gpu"]["unavailable"] for x in arms))
        summary[tag] = row
        print(tag, len(seeds), round(row["u"], 6), row["on_time"], row.get("gpu", ""))
    with args.output.open("x") as out:
        json.dump(dict(runs=rows, summary=summary), out, indent=2, allow_nan=False)
        out.write("\n")


if __name__ == "__main__":
    main()
