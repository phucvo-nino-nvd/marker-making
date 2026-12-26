"""Audit the compact archives, independently recompute pooled T/U, and price CPU phases."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from math import fsum, isclose
from pathlib import Path
from statistics import median

from phase3b.review import REFERENCE


def require(test, context):
    if not test:
        raise ValueError(str(context))


def load(path):
    return json.loads(path.read_bytes())


def score(events):
    return 100 * fsum(e["area_mm2"] for e in events) / fsum(e["fabric_mm2"] for e in events)


def summarize(root, check_files, *, hybrid=False):
    meta, report = load(root/"manifest.json"), load(root/"audit.json")
    limit, names, seed = meta["seconds"], meta["orders"], meta["seed"]
    require(meta["sha256"]["original/checker.py"] == REFERENCE, root)
    require(set(meta["arms"]) == set(report), root)
    timing = [json.loads(s) for s in (root/"times.jsonl").read_text().splitlines()]
    with (root/"cases.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    keys = {(a, n) for a in report for n in names}
    require(len(rows) == len(keys) == len(timing) and
            all({(r["arm"], r["order"]) for r in table} == keys for table in (rows, timing)), root)
    out = {}
    for index, arm in enumerate(meta["arms"]):
        summary, streams, work = report[arm], {}, Counter()
        cpus, exits = set(), []
        for name in names:
            job, = [r for r in timing if r["arm"] == arm and r["order"] == name]
            row, = [r for r in rows if r["arm"] == arm and r["order"] == name]
            path = root/arm/str(seed)/"finish"/name
            tr = load(path/"trace.json")
            expected = [int(c) for c in job["cores"].split(",")]
            physical = {meta["topology"][str(c)] for c in expected}
            require(len(physical) == 2 and not cpus & physical and job["wave"] == index
                    and sorted(expected) == tr["cpu"], path)
            cpus |= physical
            require(tr["search4"] == "finish" and tr["seed"] == seed and tr["order"] == name
                    and tr["input_sha256"] == meta["sha256"]["data/orders/"+name+".json"]
                    and (hybrid or not tr["stats"].get("gpu_layouts")) and int(row["verified"]) == 3, path)
            if check_files:
                require(sha256((path/f"{limit}.json").read_bytes()).hexdigest() == row["sha256"], path)
            stream = [e for e in tr["events"] if e["n"] == 3 and e["s"] <= limit]
            require(stream and stream[-1] == tr["checkpoints"][str(limit)] and
                    isclose(stream[-1]["u"], float(row["u"])) and
                    job["exit_s"] == float(row["exit"]) >= stream[-1]["s"], path)
            streams[name] = stream
            exits.append(job["exit_s"])
            stats = tr["stats"]
            work.update({k:stats.get(k,0) for k in
                         ("duet_rounds", "duet_failure", "duet_killed", "duet_lines")})
            work["orders_with_duet"] += bool(stats.get("duet_rounds"))
            work["calls14"] += tr["timing"]["main"].get("Native.search.14", {}).get("count",0)
            for k, value in tr["timing"]["main"].items():
                work[k] += value["exclusive_s"]
        latest = [events[-1] for events in streams.values()]
        u = score(latest)
        require(isclose(u, summary["u"]) and isclose(max(exits), summary["latest_exit"])
                and sum(t <= limit for t in exits) == summary["on_time"]
                and summary["verified"] == 3*len(names), root)
        # Independently rebuild the first three-candidate crossing at each goal.
        times = sorted({ev["s"] for stream in streams.values() for ev in stream})
        current, crossings = {}, {str(goal):None for goal in (85,86,87)}
        updates = {}
        for n, stream in streams.items():
            for e in stream:
                updates.setdefault(e["s"], {})[n] = e
        for t in times:
            current.update(updates[t])
            if len(current) == len(names):
                point = score(current.values())
                for key in crossings:
                    if crossings[key] is None and point >= float(key)-1e-8:
                        crossings[key] = t
        require(crossings == summary["hit_s"], root)
        require(summary["duet_failure"] == work["duet_failure"] == 0 and
                work["calls14"] == summary["search14_calls"] and
                work["orders_with_duet"] == summary["duet_orders"] == len(names), root)
        native = sum(v for k,v in work.items() if k.startswith("Native.search."))
        out[arm] = dict(u=u, hit_s=crossings, length_m=summary["length_m"], exit_max_s=max(exits),
                        on_time=summary["on_time"], verified=summary["verified"], cpus=len(cpus),
                        first3_median_s=median(ev[0]["s"] for ev in streams.values()),
                        main_native_s=native, main_native14_s=work["Native.search.14"],
                        main_exclusive=work)
    if "finish" in out:
        base = out["finish"]
        for arm, record in out.items():
            record["delta_pp"] = record["u"] - base["u"]
            record["saved_m"] = base["length_m"] - record["length_m"]
    return dict(seed=seed, seconds=limit, orders=names, arms=out), meta["sha256"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+", type=Path)
    parser.add_argument("--check-files", action="store_true", help="Also verify original snapshot bytes")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    shared, reports = None, {}
    for folder in args.roots:
        report, hashes = summarize(folder, args.check_files)
        require(folder.name not in reports and (shared is None or shared == hashes), folder)
        shared = hashes
        reports[folder.name] = report
        for tag, r in report["arms"].items():
            work = r["main_exclusive"]
            print(folder.name, tag, round(r["u"], 6), r["on_time"], r["verified"],
                  work["orders_with_duet"], work["duet_failure"], work["calls14"])
    with args.output.open("x") as f:
        json.dump(dict(sha256=shared, runs=reports), f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    main()
