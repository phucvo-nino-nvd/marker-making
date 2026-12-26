"""Probe remaining packing slack on audited overlap checkpoints, not cold solves.

From the checkout root: python -B -m phase4a.postprobe runs/r0 --mode duo --seconds 6
"""
import argparse
import csv
from hashlib import sha256
import json
import math
from pathlib import Path
from time import monotonic

import orjson

from order_profile import verify
from phase3b.audit_results import close, require
from phase3c import flags
from solver.cutting import master
from solver.cutting.compact4 import Compact
from solver.cutting.duo4 import Duo
from solver.cutting.explore import Portfolio
from solver.cutting.model import SIZES
from solver.cutting.native import LIB, library
from solver.cutting.planner import Planner
from solver.cutting.solver import Session


def checked_json(path, expected):
    data = path.read_bytes()
    require(sha256(data).hexdigest() == expected, path)
    return orjson.loads(data)


def restore(root, meta, row):
    seed, name = int(row["seed"]), row["order"]
    order = Path("data/orders") / (name + ".json")
    source = checked_json(order, meta["sha256"][order.as_posix()])
    path = root / str(seed) / "overlap" / name / f'{meta["seconds"]}.json'
    snap = checked_json(path, row["sha256"])
    require(int(row["verified"]) == 3 and len(snap["candidates"]) == 3
            and snap["task"] == "order" and snap["rotation"] == "free", path)
    s = Session(dict(input=source, seconds=meta["seconds"], seed=seed,
                     rotation="free", device="cpu", **flags("overlap")))
    p = Planner(s, cooperative=False)
    best = snap["candidates"][snap["best"]]
    for i, choice in enumerate(snap["candidates"]):
        markers = choice["score"]["markers"]
        plan = tuple(sorted((tuple(m["mix"][k] for k in SIZES), m["layers"]) for m in markers))
        spreads = tuple(tuple(m["spreads"]) for m in choice["result"]["markers"])
        key = (plan, spreads, None if choice is best else ("checkpoint", i))
        require(s.accept(choice["name"], choice["result"], key), (path, i, s.failures))
    require(len(s.accepted) == 3 and s.accepted[0][2]["result"] is best["result"], path)
    _, key, checked = s.accepted[0]
    score = checked["score"]
    require(close(score["utilization_pct"], float(row["u"]))
            and close(score["utilization_pct"], best["score"]["utilization_pct"])
            and close(score["length_mm"], 1000 * float(row["length_m"])), path)

    # A union across three layouts could improve the baseline before the probe.
    # Only expose the incumbent signature and reconstruct its actual poses.
    p.plan_set.clear()
    p.collect([checked])
    p.warm = key[0]
    require(p.plan_set == {p.warm} and master.products(p.warm) == p.target
            and close(master.cost(p.warm, p.lengths), score["length_mm"]), path)
    # refresh normally waits for all one-size starter columns. This replay
    # deliberately contains only a complete checked plan, never the starters.
    p.units = []
    for marker in score["markers"]:
        mix, items, poses = p.order.edit(checked["result"], marker["marker_id"], [])
        require(mix not in p.items and close(p.lengths[mix], marker["length_mm"]), path)
        p.items[mix] = items
        p.cols[mix].poses = poses
        p.best_unconstrained[mix] = p.lengths[mix], poses
    return p


def probe(root, meta, row, mode, seconds, checker_name):
    setup = monotonic()
    p = restore(root, meta, row)
    s = p.s
    op = Duo(p) if mode == "duo" else Compact(p)
    prefix = "duo_" if mode == "duo" else "compact4_"
    first = s.accepted[0][2]["score"]
    length, u = first["length_mm"], first["utilization_pct"]
    events = [(0., length, u)]
    result = s.response()
    late = 0

    def published(response):
        nonlocal result, late
        elapsed = monotonic() - start
        score = response["candidates"][response["best"]]["score"]
        if elapsed > seconds:
            late += 1
        elif score["length_mm"] < events[-1][1]:
            events.append((elapsed, score["length_mm"], score["utilization_pct"]))
            result = response

    with Portfolio(s) as search:
        require(len(search.workers) == 2, "4A native workers unavailable")
        s.publish = published
        initial = s.stats.copy()
        # This clock excludes restoration, allocation and the final offline
        # audit. Keep Planner's normal check guards and tail inside the slice.
        start = s.start = monotonic()
        s.deadline = start + seconds
        s.duration = seconds
        reason = "budget"
        while s.left() > p._tail() + .02:
            previous = s.stats[prefix + "calls"]
            op.step(search, min(.48, s.left()))
            if p.touched and not p._near_limit():
                p.refresh()
            if s.stats[prefix + "calls"] == previous:
                reason = "deferred" if s.stats[prefix + "deferred"] else "no_candidate"
                break
        elapsed = monotonic() - start

    counts = dict(s.stats - initial)
    require(not counts.get("improved") or len(events)>1 or late or p.touched or
            counts.get("plan_refresh_clipped"), ("no publication after improvement",row["order"]))
    audit = monotonic()
    checker = verify.checker.Checker(s.order.inp, cache=False)
    final = verify._verify_response(orjson.dumps(result), checker)
    _, after_length, after_u = events[-1]
    require(final["valid"] and final["verified"] == 3
            and close(final["length_mm"], after_length)
            and close(final["utilization_pct"], after_u), (row["order"], final))
    marks = {}
    for t in (1, 3, 6):
        if t <= seconds:
            stamp, mm, point = next(e for e in reversed(events) if e[0] <= t)
            marks[str(t)] = dict(last_gain_s=stamp, u=point, delta_pp=point-u, saved_mm=length-mm)
    return dict(kind="postprobe", seed=s.seed, order=row["order"], mode=mode,
                source_s=meta["seconds"], sha256=row["sha256"], budget_s=seconds,
                setup_s=start-setup, elapsed_s=elapsed, verify_s=monotonic()-audit,
                stop=reason, late_publications=late, checker=checker_name, verified=final["verified"],
                u_before=u, u_after=after_u, delta_pp=after_u-u, length_before_mm=length,
                length_after_mm=after_length, saved_mm=length-after_length,
                checkpoints=marks, counts=counts)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--orders", nargs="+")
    cli.add_argument("--seconds", type=float, default=6.)
    cli.add_argument("--mode", choices=("duo", "compact"), default="duo")
    args = cli.parse_args()
    meta = orjson.loads((args.root / "manifest.json").read_bytes())
    names = args.orders or meta["orders"]
    require(math.isfinite(args.seconds) and args.seconds > 0 and "overlap" in meta["variants"]
            and set(names) <= set(meta["orders"]) and len(set(names)) == len(names)
            and all(Path(n).name == n and n not in ("", ".", "..") for n in names), args.root)
    rows = {}
    with (args.root / "cases.csv").open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["arm"] == "overlap" and row["order"] in names:
                key = int(row["seed"]), row["order"]
                require(key not in rows and key[0] in meta["seeds"], key)
                rows[key] = row
    jobs = [(s, n) for s in meta["seeds"] for n in names]
    require(set(jobs) == set(rows) and len(jobs) == len(rows) > 0, args.root)
    require(library(LIB).iu_search4_version() == 1, LIB)
    checker_name = "solver_cache_off"
    reference = Path("original/checker.py")
    if reference.is_file():
        from phase3b.review import use_reference
        use_reference(reference)
        checker_name = "original_cache_off"
    for key in jobs:
        summary = probe(args.root, meta, rows[key], args.mode, args.seconds, checker_name)
        print(json.dumps(summary, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
