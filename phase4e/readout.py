"""Recompute pooled holdout results from the compact CSVs. No solver or CUDA needed."""
import argparse
import csv
import hashlib
import json
from math import fsum, isclose
from pathlib import Path
from statistics import fmean


def require(ok, context):
    if not ok:
        raise ValueError("Evidence mismatch in "+str(context))


def load(path):
    return json.loads(path.read_bytes())


def close(a, b):
    return isclose(a, b, rel_tol=1e-12, abs_tol=1e-9)


def report(root):
    plan, summary = load(root/"design.json"), load(root/"summary.json")
    waves = plan["waves"]
    require([w["seed"] for w in waves] == [1061,1303,1487,1607,1879,2029], "seeds")
    tags, names = set(plan["settings"]), set(summary["orders"])
    require({"finish","escape"} <= tags and len(names) == 11, "reference and orders")
    require(len({tuple(w["arms"]) for w in waves}) == 6, "wave order")
    for a in tags:
        for b in tags-{a}:
            require(sum(w["arms"].index(a) < w["arms"].index(b) for w in waves) == 3, "balance")

    totals = {k: [] for k in tags}
    reference, areas = None, {}
    for w in waves:
        seed = str(w["seed"])
        path = root/("e120s"+seed)
        raw = (path/"manifest.json").read_bytes()
        m = json.loads(raw)
        require(hashlib.sha256(raw).hexdigest() == summary["manifest_sha256"][seed], path)
        require(m["settings"] == plan["settings"] and m["seconds"] == 120
                and all(m[k] == v for k,v in w.items()) and set(m["orders"]) == names
                and set(m["arms"]) == tags, path)
        if reference is None:
            reference = m["sha256"]
        require(m["sha256"] == reference and all(reference[k] == v for k,v in plan["binaries"].items()), path)
        with (path/"cases.csv").open(newline="") as f:
            rows = list(csv.DictReader(f))
        require(len(rows) == 11*len(tags), path)
        timings = [json.loads(s) for s in (path/"times.jsonl").read_text().splitlines()]
        keys = {(job["arm"],job["order"]):job for job in timings}
        require(len(timings) == len(keys) == len(rows), path)
        for tag in tags:
            cases = [r for r in rows if r["arm"] == tag]
            require(len(cases) == 11 and {r["order"] for r in cases} == names, tag)
            for r in cases:
                order = r["order"]
                job = keys[tag,order]
                area = float(r["area_mm2"])
                require(0 < area and close(areas.setdefault(order, area), area)
                        and r["seed"] == seed and int(r["verified"]) == 3
                        and job["seed"] == int(seed) and job["wave"] == w["arms"].index(tag)
                        and float(r["ready"]) <= float(r["last"]) <= float(r["exit"]) <= 120
                        and float(r["exit"]) == job["exit_s"] and int(r["duet_failure"]) == 0
                        and close(float(r["u"]), 100*area/float(r["fabric_mm2"]))
                        and close(float(r["length_m"])*1000*float(r["width"]), float(r["fabric_mm2"])), r["order"])
            def total(k):
                return fsum(float(r[k]) for r in cases)
            u = 100*total("area_mm2")/total("fabric_mm2")
            audit = summary["runs"][seed][tag]
            require(close(u, audit["u"]) and close(total("length_m"), audit["length_m"])
                    and audit["verified"] == 33 and audit["on_time"] == 11, tag)
            totals[tag].append(dict(u=u, length_m=total("length_m"), evals=total("native_evals"),
                                    rss=max(float(r["rss_mib"]) for r in cases),
                                    exit=max(float(r["exit"]) for r in cases),
                                    calls=total("search14_calls"), time14=total("search14_s")))
    out = {}
    for tag, values in sorted(totals.items()):
        mean = lambda k: fmean(r[k] for r in values)
        row = summary["summary"][tag]
        require(close(mean("u"), row["u"]) and close(mean("length_m"), row["length_m"]), tag)
        out[tag] = dict(u=mean("u"), length_m=mean("length_m"), evals=mean("evals"),
                        calls14=mean("calls"), seconds14=mean("time14"),
                        max_exit=max(r["exit"] for r in values), peak_rss_mib=max(r["rss"] for r in values))
    return out


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    print(json.dumps(report(cli.parse_args().directory), indent=2, allow_nan=False))
