"""Summarize comparable, independently audited 11-order waves; never select by order."""
import argparse
import json
from math import fsum
from pathlib import Path
from statistics import fmean, median


def combine(roots):
    tags = seeds = budget = hashes = orders = None
    results = {}
    for root in roots:
        manifest = json.loads((root/"manifest.json").read_bytes())
        audited = json.loads((root/"audit.json").read_bytes())
        study = json.loads((root/"study.json").read_bytes())
        if tags is None:
            tags = set(manifest["arms"])
            seeds, budget, orders, hashes = set(), manifest["seconds"], manifest["orders"], manifest["sha256"]
        seed = manifest["seed"]
        if (seed in seeds or manifest["sha256"] != hashes or study["sha256"] != hashes
                or len(set(orders)) != 11 or orders != manifest["orders"]
                or set(manifest["arms"]) != tags or set(audited) != tags or "finish" not in tags
                or budget != manifest["seconds"]):
            raise ValueError(f"Incompatible manifests at {root}")
        checked = study["runs"][root.name]["arms"]
        for name, arm in audited.items():
            if (arm["u"] != checked[name]["u"] or arm["hit_s"] != checked[name]["hit_s"]
                    or arm["on_time"] != 11 or arm["verified"] != 33
                    or arm["duet_failure"] or arm["latest_exit"] > budget or checked[name]["cpus"] != 22):
                raise ValueError(f"Invalid or late {root} {name}")
        seeds.add(seed)
        results[seed] = audited
    summary = {}
    for tag in sorted(tags):
        values = [results[s][tag] for s in sorted(seeds)]
        item = {k:fmean(a[k] for a in values)
                for k in ("u","length_m","delta_pp","saved_m","search14_calls","search14_s")}
        item.update(wins=sum(a["delta_pp"] > 1e-8 for a in values),
                    min_delta=min(a["delta_pp"] for a in values),
                    max_delta=max(a["delta_pp"] for a in values),
                    max_exit=max(a["latest_exit"] for a in values),
                    verified=sum(a["verified"] for a in values))
        item["thresholds"] = {}
        for k in ("85","86","87"):
            hits = [a["hit_s"][k] for a in values if a["hit_s"][k] is not None]
            item["thresholds"][k] = dict(hits=len(hits), total=len(values),
                                         median_s=median(hits) if len(hits)==len(values) else None)
        item["at_s"] = {k:fsum(a["at_s"][k] for a in values)/len(values)
                        for k in values[0]["at_s"] if all(a["at_s"][k] is not None for a in values)}
        summary[tag] = item
    return dict(seeds=sorted(seeds), seconds=budget, files=len(hashes), summary=summary, runs=results)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("roots", type=Path, nargs="+")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    data = combine(args.roots)
    with args.output.open("x") as out:
        json.dump(data, out, indent=2, allow_nan=False)
        out.write("\n")
    for name, row in data["summary"].items():
        print(name, "mean", round(row["u"],6), "delta", round(row["delta_pp"],6),
              "wins", row["wins"], "thresholds", row["thresholds"])


if __name__ == "__main__":
    main()
