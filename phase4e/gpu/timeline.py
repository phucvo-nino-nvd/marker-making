"""Extract a compact, device-anonymous report from one Nsight Systems SQLite export."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sqlite3

from phase4e.gpu.audit import verify


def summary(intervals):
    ordered = sorted(intervals)
    if not ordered or any(s < 0 or e < s for s, e in ordered):
        raise ValueError("Missing or invalid profiling intervals")
    wall, end = 0, 0
    for start, stop in ordered:
        wall += max(0, stop-max(start, end))
        end = max(stop, end)
    ns = sorted(e-s for s,e in ordered)
    return dict(calls=len(ns), cumulative_s=sum(ns)*1e-9, union_s=wall*1e-9,
                p50_us=ns[(len(ns)-1)//2]/1000, max_us=ns[-1]/1000)


def timeline(db, trace):
    d = verify(trace, "both", trace["gpu4e"]["uuid"])
    out = {k: trace[k] for k in ("order", "seed", "budget_s")}
    out.update(placement=d["placement"], population=d["population"], probe_s=d["lease"]["probe_s"])
    groups = {}
    for kind, name in (("KERNEL","shortName"), ("RUNTIME","nameId"), ("MEMCPY",None)):
        table = "CUPTI_ACTIVITY_KIND_"+kind
        groups[kind] = list(db.execute("select start, end from "+table))
        out[kind] = summary(groups[kind])
        if name:
            by_name = defaultdict(list)
            for label, start, end in db.execute(
                    f"select s.value, r.start, r.end from {table} r join StringIds s on s.id=r.{name}"):
                by_name[label].append((start, end))
            if sum(map(len, by_name.values())) != len(groups[kind]):
                raise ValueError("Missing Nsight labels")
            out[kind]["breakdown"] = {k: summary(v) for k,v in sorted(by_name.items())}
    out["gpu_kernel_or_copy"] = summary(groups["KERNEL"]+groups["MEMCPY"])
    return out


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("sqlite", type=Path)
    cli.add_argument("trace", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    with sqlite3.connect(args.sqlite.resolve().as_uri()+"?mode=ro&immutable=1", uri=True) as db:
        data = timeline(db, json.loads(args.trace.read_bytes()))
    with args.output.open("x") as out:
        json.dump(data, out, allow_nan=False, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()
