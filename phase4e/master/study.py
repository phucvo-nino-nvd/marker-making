"""Offline restricted-master study on 4D order snapshots, without repacking."""
from __future__ import annotations

import argparse
import glob
import json
import math
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

import highspy
import numpy as np

from order_profile import verify
from phase3b.review import REFERENCE, use_reference
from solver.cutting import master
from solver.cutting.model import parse_mix


def require(condition, message):
    if not condition:
        raise ValueError(message)


def dual_bound(demand, lengths, raw):
    """Repair tiny dual infeasibilities exactly for the supplied float costs."""
    prices = tuple(map(Fraction, raw))

    def value(mix):
        return sum(x * y for x, y in zip(mix, prices))

    # Subtracting the same amount from all prices decreases a column's
    # left-hand side by that amount times the number of sets in the marker.
    shift = max(Fraction(), max((value(m) - Fraction(c)) / sum(m) for m, c in lengths.items()))
    prices = tuple(p - shift for p in prices)
    if value(demand) < 0:
        prices = (Fraction(),) * len(demand)
    require(all(value(m) <= Fraction(c) for m, c in lengths.items()), "invalid dual")
    bound = value(demand)
    approx = float(bound)
    if Fraction(approx) > bound:
        approx = math.nextafter(approx, -math.inf)
    return approx, list(map(str, prices))


def optimize(demand, lengths, warm, seconds):
    """LP dual plus a small integer master, retaining a feasible plan on timeout."""
    require(master.products(warm) == demand, "infeasible template")
    mixes = sorted(lengths)
    n = len(mixes)
    model = highspy.Highs()
    for key, value in (("output_flag", False), ("threads", 1), ("parallel", "off"),
                       ("mip_rel_gap", 0.), ("mip_abs_gap", 0.), ("time_limit", seconds)):
        require(model.setOptionValue(key, value) == highspy.HighsStatus.kOk, key)
    a = np.asarray(mixes, dtype=np.float64)
    columns, rows = np.nonzero(a)
    idx = np.arange(n, dtype=np.int32)
    offsets = np.searchsorted(columns, idx)
    model.addRows(4, demand, demand, 0, [], [], [])
    model.addCols(n, [lengths[m] for m in mixes], np.zeros(n), np.full(n, highspy.kHighsInf),
                  len(rows), offsets, rows, a[columns, rows])
    require(model.run() != highspy.HighsStatus.kError, "LP solver failed")
    lp = model.getSolution()
    bound, prices = dual_bound(demand, lengths, lp.row_dual if lp.dual_valid else [0.] * 4)
    model.changeColsIntegrality(n, idx, np.ones(n, dtype=np.uint8))
    initial = dict(warm)
    model.setSolution(n, idx, [initial.get(m, 0) for m in mixes])
    require(model.run() != highspy.HighsStatus.kError, "MIP solver failed")
    status = model.getModelStatus()
    result = model.getSolution()
    plan = warm
    if result.value_valid:
        raw = result.col_value
        proposed = tuple((m, round(x)) for m, x in zip(mixes, raw) if round(x) > 0)
        if master.products(proposed) == demand and master.cost(proposed, lengths) < master.cost(plan, lengths):
            plan = proposed
    cost = master.cost(plan, lengths)
    optimal = status == highspy.HighsModelStatus.kOptimal
    if optimal:
        require(math.isclose(cost, model.getObjectiveValue(), rel_tol=1e-10, abs_tol=1e-6),
                "MIP optimum and reconstructed plan differ")
    require(bound <= cost + 1e-6, "dual exceeds incumbent")
    return plan, dict(status=model.modelStatusToString(status), optimal=optimal,
                      seconds=model.getRunTime(), lp_lower_mm=bound, dual_prices=prices)


def read_snapshot(path, checker, digest):
    raw = path.read_bytes()
    reply = json.loads(raw, object_pairs_hook=verify._unique)
    tr = json.loads(path.with_name("trace.json").read_bytes(), object_pairs_hook=verify._unique)
    seed = int(path.parents[2].name)
    require(path.parents[1].name == tr["variant"] == tr["search4"] == "finish"
            and tr["seed"] == seed and path.stem == str(tr["budget_s"]) == "120", path)
    choices = reply["candidates"]
    require(len(choices) == 3 and reply.get("task", "order") == "order"
            and reply.get("rotation", "free") == "free", path)
    # Recompute the individual columns. Earlier audits verify the aggregate
    # score and layout, not necessarily each entry of the published summary.
    scores = []
    for choice in choices:
        score = checker.check(choice["result"], rotation="free", limits=None,
                              elapsed_s=choice["score"]["elapsed_s"])
        require(score["valid"] and choice["score"]["valid"] is True, (path, score["errors"]))
        require(all(math.isclose(score[key], choice["score"][key], rel_tol=1e-12, abs_tol=1e-9)
                    for key in verify.METRICS), (path, "score"))
        scores.append(score)
    best = reply["best"]
    require(best in range(3) and scores[best]["length_mm"] == min(s["length_mm"] for s in scores),
            (path, "best"))
    row = dict(scores[best], input_sha256=digest, tag="finish", sample=path.parent.name,
               seconds=120, choices=3)
    verify._check_trace(tr, row)
    return list(zip(choices, scores)), dict(path=str(path), sha256=sha256(raw).hexdigest(),
                                           best=best, length_mm=row["length_mm"])


def rebuild(plan, columns, lengths, checker):
    """Use original vertices and sets. Reassign marker IDs and spread counts."""
    markers, placements, sources = [], [], []
    for i, (mix, layers) in enumerate(plan, 1):
        rows, source = columns[mix]
        markers.append(dict(marker_id=i, spreads=[layers]))
        placements.extend(dict(r, marker_id=i) for r in rows)
        sources.append(dict(mix=mix, layers=layers, **source))
    score = checker.check(dict(markers=markers, placements=placements), rotation="free", limits=None)
    require(score["valid"], score["errors"])
    require(math.isclose(score["length_mm"], master.cost(plan, lengths), rel_tol=1e-12),
            "reconstructed length mismatch")
    return sources


def study_order(name, paths, seconds):
    raw = (verify.ORDERS / (name + ".json")).read_bytes()
    digest = sha256(raw).hexdigest()
    inp = json.loads(raw, object_pairs_hook=verify._unique)
    checker = verify.checker.Checker(inp, cache=False)
    demand = parse_mix(inp["order"])
    lengths, columns, templates, snapshots = {}, {}, [], {}
    for label, path in sorted(paths.items()):
        choices, snapshots[label] = read_snapshot(path, checker, digest)
        for i, (choice, score) in enumerate(choices):
            area = score["area_mm2"]
            counts = Counter()
            by_marker = defaultdict(list)
            for row in choice["result"]["placements"]:
                by_marker[row["marker_id"]].append(row)
            for marker in score["markers"]:
                mix, length = parse_mix(marker["mix"]), marker["length_mm"]
                counts[mix] += marker["layers"]
                if length < lengths.get(mix, math.inf):
                    mid = marker["marker_id"]
                    lengths[mix] = length
                    columns[mix] = by_marker[mid], dict(snapshot=label, candidate=i, marker_id=mid)
            plan = tuple(sorted(counts.items()))
            require(master.products(plan) == demand, (path, "counts"))
            templates.append((plan, label, i))
    best = min(r["length_mm"] for r in snapshots.values())
    warm, label, candidate = min(templates, key=lambda t: master.cost(t[0], lengths))
    fixed = master.cost(warm, lengths)
    plan, solver = optimize(demand, lengths, warm, seconds)
    cost = master.cost(plan, lengths)
    require(cost <= fixed <= best + 1e-6, name)
    fixed_sources = rebuild(warm, columns, lengths, checker)
    sources = rebuild(plan, columns, lengths, checker) if plan != warm else fixed_sources
    stages = dict(best=best, fixed=fixed, integer=cost, lp_bound=solver["lp_lower_mm"])
    return dict(order=name, input_sha256=digest, width=inp["W"], area_mm2=area, demand=demand,
                snapshots=snapshots, distinct_mixes=len(lengths), templates=len(set(t[0] for t in templates)),
                columns=[dict(mix=m, length_mm=lengths[m], **columns[m][1]) for m in sorted(lengths)],
                fixed_template=[label, candidate], fixed_sources=fixed_sources, integer_sources=sources,
                length_mm=stages, utilization_pct={k: 100 * area / (inp["W"] * v) if v else None
                                                  for k, v in stages.items()},
                replace_saved_m=(best - fixed) / 1000., remix_saved_m=(fixed - cost) / 1000.,
                remix_upper_m=(fixed - solver["lp_lower_mm"]) / 1000., solver=solver)


def summarize(rows):
    area = math.fsum(row["area_mm2"] for row in rows)

    def pool(length):
        fabric = math.fsum(row["width"] * length(row) for row in rows)
        return dict(length_m=math.fsum(length(row) for row in rows) / 1000.,
                    u=100 * area / fabric if fabric else None)

    stages = {k: pool(lambda r: r["length_mm"][k]) for k in rows[0]["length_mm"]}
    runs = {k: pool(lambda r: r["snapshots"][k]["length_mm"]) for k in rows[0]["snapshots"]}
    return dict(orders=len(rows), snapshots=len(runs) * len(rows), optimal=sum(r["solver"]["optimal"] for r in rows),
                runs=runs, stages=stages,
                replace_pp=stages["fixed"]["u"] - stages["best"]["u"],
                remix_pp=stages["integer"]["u"] - stages["fixed"]["u"],
                remix_saved_m=stages["fixed"]["length_m"] - stages["integer"]["length_m"],
                remix_upper_pp=(stages["lp_bound"]["u"] - stages["fixed"]["u"]
                                if all(r["length_mm"]["lp_bound"] > 0 for r in rows) else None))


def group(patterns):
    matrix = defaultdict(dict)
    for pattern in patterns:
        variants = ([pattern.replace("{escape,finish}", a) for a in ("escape", "finish")]
                    if "{escape,finish}" in pattern else [pattern])
        for item in variants:
            matches = sorted(glob.glob(item))
            require(matches, f"No match for {item}")
            for file in matches:
                path = Path(file)
                arm, seed = path.parents[3].name, path.parents[2].name
                label = f"{arm}/{int(seed)}"
                row = matrix[path.parent.name]
                require(label not in row, f"Duplicate {label} for {path.parent.name}")
                row[label] = path
    all_labels = set().union(*matrix.values())
    for name, row in matrix.items():
        require(set(row) == all_labels, f"Missing runs for {name}: {all_labels - set(row)}")
    return matrix


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("patterns", nargs="+")
    cli.add_argument("--checker", type=Path, default=Path("original/checker.py"))
    cli.add_argument("--seconds", type=float, default=2., help="HiGHS time limit per order")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    require(not args.output.exists(), args.output)
    require(math.isfinite(args.seconds) and args.seconds > 0, args.seconds)
    use_reference(args.checker)
    matrix = group(args.patterns)
    rows = [study_order(name, paths, args.seconds) for name, paths in sorted(matrix.items())]
    summary = summarize(rows)
    report = dict(reference_sha256=REFERENCE, size_order=["S", "M", "L", "XL"],
                  seconds=args.seconds, summary=summary, orders=rows)
    data = json.dumps(report, indent=2, allow_nan=False)
    with args.output.open("x", encoding="utf-8") as out:
        out.write(data + "\n")
    print(json.dumps(summary, allow_nan=False))


if __name__ == "__main__":
    main()
