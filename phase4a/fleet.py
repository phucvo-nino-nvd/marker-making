"""Compare audited, single-seed 4A campaigns from separate 24-core hosts.

Run python -B -m phase4a.fleet ROOT ROOT ROOT [ROOT ...]. Only the five
summary files are needed. Geometry verification remains the job of audit.py.
"""
import argparse
import csv
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import fmean

from phase3a.summarize import load
from phase3b.audit_results import close, require
from phase3b.review import REFERENCE
from phase4a.confirm import experiment, summarize


BASE = "overlap"
DEV = 223
HITS = ("hit85_s", "hit86_s", "hit87_s")
MARKS = ("30", "60", "120")


def _validate(root, meta):
    """Cross-check the audited rows against each wave of pinned runs."""
    names, tags = meta["orders"], meta["variants"]
    require(len(meta["seeds"]) == 1 and len(names) == len(set(names)) == 11
            and len(tags) == len(set(tags)) > 1 and tags[0] == BASE, root)
    seed, = meta["seeds"]
    cores, topo = meta["cores"], meta["topology"]
    require(len(cores) == len(set(cores)) == len({topo[str(c)] for c in cores}) == 24,
            f"{root} core topology")
    hashes = meta["sha256"]
    expected = {"solver/cutting/checker.py", "solver/cutting/solver.py",
                "solver/cutting/native/libcutting.so", "solver/cutting/native/libpopulation.so",
                "solver/target/release/strip", "phase4a/campaign.py", "phase3b/case.py"}
    expected.update(f"data/orders/{n}.json" for n in names)
    require(expected <= hashes.keys() and all(len(h) == 64 for h in hashes.values()),
            f"{root} incomplete manifest")
    audit = load(root/"audit.json")
    keys = {(n, t) for n in names for t in tags}
    require(audit["verified"] == 3*len(keys) and set(audit["arms"]) == set(tags), root)
    with (root/"cases.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    by_key = {(r["order"], r["arm"]): r for r in rows}
    require(len(rows) == len(keys) and by_key.keys() == keys
            and all(int(r["seed"]) == seed for r in rows), f"{root} cases")
    waves, busy = {}, {}
    for line in (root/"times.jsonl").read_text().splitlines():
        j = json.loads(line)
        n, t, w = j["order"], j["variant"], j["wave"]
        require((n, t) in by_key and j["seed"] == seed and not j["gpu"], f"{root} job")
        row = by_key.pop((n, t))
        cpus = list(map(int, j["cores"].split(",")))
        require(len(cpus) == len(set(cpus)) == 2 and set(cpus) <= set(cores)
                and waves.setdefault(n, w) == w and not busy.setdefault(w, set()).intersection(cpus),
                f"{root} wave {w} {n} {t}")
        busy[w].update(cpus)
        require(0 <= j["first3"] <= float(row["ready"]) <= meta["seconds"]
                and close(j["last"], float(row["last"]))
                and close(j["exit_s"], float(row["exit"])) and math.isfinite(j["exit_s"])
                and close(j["u"], float(row["u"])), f"{root} times {n} {t}")
    require(not by_key and max(map(len, busy.values())) == 24, f"{root} wave coverage")
    return seed


def _mean(values):
    """Do not censor the seeds which never hit a threshold."""
    values = list(values)
    return fmean(values) if None not in values else None


def _group(records, tag, seconds):
    result = summarize(records, tag, seconds)
    for arm in (BASE, tag):
        summary = result["arms"][arm]
        summary["ready"] = summary["cases"]  # experiment() requires a timed triple per case.
        for key in HITS:
            values = [pair[arm]["curve"].get(key) for pair in records.values()]
            require(all(v is None or 0 <= v <= seconds for v in values), (arm, key))
            summary[key] = _mean(values)
            summary[key+"_count"] = sum(v is not None for v in values)
    for seed, pair in records.items():
        p = result["paired"][seed]
        left, right = pair[BASE], pair[tag]
        p["arms"] = {}
        for arm, data in pair.items():
            rows, point, curve = data["rows"], data["point"], data["curve"]
            require(close(curve["u_at"][str(seconds)], point["u"])
                    and close(point["length_m"], math.fsum(x["length_m"] for x in rows.values())),
                    (seed, arm, "curve"))
            p["arms"][arm] = dict(u=point["u"], exited=sum(x["exit"] <= seconds for x in rows.values()),
                                  written=sum(x["last"] <= seconds for x in rows.values()),
                                  **{k:curve.get(k) for k in HITS})
        p["omit_pp"] = right["point"]["omit"]
        p["saved_m2"] = math.fsum(x["fabric_mm2"] - right["rows"][name]["fabric_mm2"]
                                    for name, x in left["rows"].items())/1e6
        require(close(p["saved_m"], left["point"]["length_m"] - right["point"]["length_m"]),
                (seed, "saved_m"))
        a, b = left["curve"]["u_at"], right["curve"]["u_at"]
        p["delta_at_pp"] = {k:b[k]-a[k] if k in a and k in b else None for k in MARKS}
    result["delta_at_pp"] = {k:_mean(p["delta_at_pp"][k] for p in result["paired"].values())
                              for k in MARKS}
    result["ties"] = result["arms"][tag]["cases"] - result["wins"] - result["losses"]
    return result


def fleet(roots):
    roots = [Path(root) for root in roots]
    require(len(roots) >= 3, "at least three roots")
    first = load(roots[0]/"manifest.json")
    machines = {}
    for root in roots:
        meta = load(root/"manifest.json")
        seed = _validate(root, meta)
        require(seed not in machines, f"reused seed {seed}")
        for key in ("python", "seconds", "variants"):
            require(meta[key] == first[key], f"{root} {key}")
        require(set(meta["orders"]) == set(first["orders"]), f"{root} orders")
        a, b = first["sha256"], meta["sha256"]
        for filename in a.keys() | b.keys():
            require(a.get(filename) == b.get(filename), f"{root} SHA256 {filename}")
        machines[seed] = (root, meta["kernel"])
    require({DEV, 317, 727} <= machines.keys(), "missing development or confirmation seed")
    seeds = [DEV, *sorted(machines.keys() - {DEV})]
    kernels = {s:machines[s][1] for s in seeds}
    digest = sha256(json.dumps(first["sha256"], sort_keys=True).encode()).hexdigest()
    result = dict(seeds=seeds, orders=sorted(first["orders"]), variants=first["variants"],
                  budget_s=first["seconds"], cores_per_host=24, python=first["python"],
                  kernels=kernels, kernel_differs=len(set(kernels.values())) > 1,
                  reference=REFERENCE, manifest_hashes_sha256=digest, comparisons={})
    for tag in first["variants"][1:]:
        records = {}
        for seed in seeds:
            _, data = experiment(machines[seed][0], tag)
            records[seed] = data[seed]
            for n, row in data[seed][BASE]["rows"].items():
                reference = records[DEV][BASE]["rows"][n]
                require(all(close(row[k], reference[k]) for k in ("area_mm2", "width")),
                        (seed, n, "order"))
        groups = dict(development={DEV:records[DEV]},
                      held_out={s:records[s] for s in seeds[1:]}, combined=records)
        result["comparisons"][tag] = {k:_group(group, tag, first["seconds"])
                                       for k, group in groups.items()}
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("roots", nargs="+", type=Path)
    print(json.dumps(fleet(cli.parse_args().roots), indent=2, allow_nan=False))
