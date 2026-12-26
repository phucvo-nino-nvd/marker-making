"""Pair whole orders from compact 4D evidence. Never reselect winners across arms."""
import argparse
import csv
from hashlib import sha256
import json
from math import fsum, isclose
from pathlib import Path
from statistics import fmean, median

from phase4c.cli.compare import combine
from phase4d.campaign import config


def require(ok, context):
    if not ok:
        raise ValueError(context)


def score(rows):
    return 100 * fsum(float(r["area_mm2"]) for r in rows) / fsum(float(r["fabric_mm2"]) for r in rows)


def paired(paths):
    result = combine(paths)
    seconds = result["seconds"]
    records = {}
    for folder in paths:
        manifest = json.loads((folder/"manifest.json").read_bytes())
        seed = manifest["seed"]
        names = manifest["orders"]
        require(len(names)==11 and "dev3-105-pcs" in names, names)
        settings = {a:config(a) for a in manifest["arms"]}
        require(manifest["settings"]==settings, "wrong control or flags")
        with (folder/"cases.csv").open(newline="") as f:
            rows = list(csv.DictReader(f))
        table = {(r["arm"],r["order"]):r for r in rows}
        require(len(rows)==len(table)==len(names)*len(settings), "incomplete matrix")
        for tag in settings:
            cells = [table[tag,n] for n in names]
            for r in cells:
                require(r["on_time"]=="True" and int(r["verified"])==3 and
                        int(r["seed"])==seed and 0<float(r["exit"])<=seconds, r["order"])
            require(isclose(score(cells), result["runs"][seed][tag]["u"], abs_tol=1e-9), tag)
        for tag in sorted(settings.keys()-{"finish"}):
            by_order = {}
            base = [table["finish",n] for n in names]
            trial = [table[tag,n] for n in names]
            omit = {}
            for i,n in enumerate(names):
                a,b = base[i], trial[i]
                require(isclose(float(a["area_mm2"]), float(b["area_mm2"]), rel_tol=1e-9), n)
                by_order[n] = dict(saved_m=float(a["length_m"])-float(b["length_m"]),
                                   saved_m2=(float(a["fabric_mm2"])-float(b["fabric_mm2"]))/1e6,
                                   delta_pp=float(b["u"])-float(a["u"]))
                omit[n] = score(trial[:i]+trial[i+1:])-score(base[:i]+base[i+1:])
            ref, candidate = result["runs"][seed]["finish"], result["runs"][seed][tag]
            records.setdefault(tag,{})[seed] = dict(
                orders=by_order, without_one_pp=omit,
                t87_ratio=ref["hit_s"]["87"]/candidate["hit_s"]["87"]
                    if ref["hit_s"]["87"] and candidate["hit_s"]["87"] else None)
    summary = {}
    for tag, values in records.items():
        pooled = {}
        for name in names:
            parts = [v["orders"][name] for v in values.values()]
            pooled[name] = dict(mean_saved_m=fmean(x["saved_m"] for x in parts),
                                mean_saved_m2=fmean(x["saved_m2"] for x in parts),
                                wins=sum(x["saved_m"]>1e-7 for x in parts),
                                without_pp=fmean(v["without_one_pp"][name] for v in values.values()))
        ratios = [v["t87_ratio"] for v in values.values()]
        summary[tag] = dict(wins=sum(x["wins"] for x in pooled.values()),
                            pairs=len(names)*len(values), orders=pooled,
                            t87_ratio=median(ratios) if all(ratios) else None)
    return dict(seconds=seconds, summary=summary, paired=records)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("roots", type=Path, nargs="+")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    data = paired(args.roots)
    data["cases_sha256"] = {d.name:sha256((d/"cases.csv").read_bytes()).hexdigest() for d in args.roots}
    with args.output.open("x") as f:
        json.dump(data,f,indent=2,allow_nan=False)
        f.write("\n")
    for tag, info in data["summary"].items():
        pairs = info["orders"]
        print(tag, info["wins"],"/",info["pairs"], "paired median T87 ratio",info["t87_ratio"])
        print("delta pp without dev3", pairs["dev3-105-pcs"]["without_pp"])
        print("delta pp leave one out",min(x["without_pp"] for x in pairs.values()),
              max(x["without_pp"] for x in pairs.values()))


if __name__ == "__main__":
    main()
