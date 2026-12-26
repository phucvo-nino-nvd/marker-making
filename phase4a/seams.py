"""Offline rigid-seam diagnostic for the 11 audited R0 orders, seed 223.

Only double the marker with the largest layers * length. Fix the left copy
and translate the right copy horizontally, either unchanged or half-turned
about the marker rectangle's center. Stop 1e-6 mm short of first contact.
No vertical offset, crossing a contact,
local repacking, different donor, or search for another integer plan.
This measures potential on saved layouts, not improvement at equal wall time.

Run from the checkout root with original/checker.py available:
    python -B -m phase4a.seams ../r0/runs/r0 > runs/seams.json
"""
import argparse
import csv
import json
import math
from pathlib import Path
from time import monotonic

import orjson

from order_profile import verify
from phase3b.audit_results import close, require
from phase3b.review import REFERENCE, use_reference
from phase4a.postprobe import restore
from solver.cutting.master import split


def edges(rows):
    """Nonhorizontal segments as xmin, xmax, ymin, ymax, x(ymin), dx/dy."""
    for row in rows:
        points = row["vertices"]
        for (x, y), (u, v) in zip(points, points[1:] + points[:1]):
            if y == v:
                continue
            yield min(x, u), max(x, u), min(y, v), max(y, v), x if y < v else u, (u-x)/(v-y)


def first_contact(left, right):
    # For every common interior scan line, the right copy must start beyond
    # max(x_left) - min(x_right). The supremum of each edge-pair difference
    # is attained at one end of its shared y interval. Skip pairs that only
    # touch at one y, or whose x bounds cannot raise the current maximum.
    right = sorted(right)
    shift = 0.
    for _, xmax, low, high, x, slope in sorted(left, key=lambda e: -e[1]):
        if xmax - right[0][0] <= shift:
            break
        for xmin, _, bottom, top, u, gradient in right:
            if xmax - xmin <= shift:
                break
            lo, hi = max(low, bottom), min(high, top)
            if lo < hi:
                for y in (lo, hi):
                    shift = max(shift, (x + slope*(y-low)) - (u + gradient*(y-bottom)))
    return shift + 1e-6


def join(result, marker, left, right, shift, cap):
    mid = marker["marker_id"]
    pairs, odd = divmod(marker["layers"], 2)
    new = 1 + max(m["marker_id"] for m in result["markers"])
    markers = [m for m in result["markers"] if m["marker_id"] != mid]
    rows = [r for r in result["placements"] if r["marker_id"] != mid]
    if odd:
        markers.append(dict(marker_id=mid, spreads=[1]))
        rows.extend(left)
    markers.append(dict(marker_id=new, spreads=split(pairs, cap)))
    offset = 1 + max(r["set_id"] for r in left)
    rows.extend(dict(r, marker_id=new) for r in left)
    rows.extend(dict(r, marker_id=new, set_id=r["set_id"] + offset,
                     vertices=[[x + shift, y] for x, y in r["vertices"]]) for r in right)
    return dict(markers=markers, placements=rows)


def probe(root, meta, row):
    start = monotonic()
    p = restore(root, meta, row)
    width = p.order.width
    choices = [item for _, _, item in p.s.accepted]
    result, score = choices[0]["result"], choices[0]["score"]
    marker = max(score["markers"], key=lambda x: x["layers"] * x["length_mm"])
    length, before = marker["length_mm"], score["length_mm"]
    pairs, odd = divmod(marker["layers"], 2)
    checker = verify.checker.Checker(p.order.inp, cache=False)
    ready = monotonic()
    options = []
    if pairs:
        left = [r for r in result["placements"] if r["marker_id"] == marker["marker_id"]]
        boundary = list(edges(left))
        rotated = [dict(r, vertices=[[length-x, width-y] for x, y in r["vertices"]])
                   for r in left]
        for angle, right in ((0, left), (180, rotated)):
            shift = first_contact(boundary, edges(right) if angle else boundary)
            extent = max(x for r in right for x, _ in r["vertices"])
            gain = 2*length - max(length, extent + shift)
            options.append((gain, angle, shift, right))
    profile_s = monotonic() - ready
    verify_s = 0.

    def audit(batch):
        nonlocal verify_s
        stamp = monotonic()
        checked = verify._verify_response(orjson.dumps(dict(
            task="order", rotation="free", best=0, candidates=batch)), checker)
        verify_s += monotonic() - stamp
        return checked

    # The shorter predicted result is tried first. A rejected proposal earns
    # no credit. The other two choices include the untouched source incumbent.
    angles = {str(a): dict(shift_mm=x, predicted_pair_mm=g, status="untried")
              for g, a, x, _ in options}
    outcome = "no_pair" if not pairs else "no_gain"
    chosen = final = None
    for gain, angle, shift, right in sorted(options, key=lambda t: -t[0]):
        info = angles[str(angle)]
        if gain <= 1e-7:
            info["status"] = "no_gain"
            continue
        trial = join(result, marker, left, right, shift, p.cap)
        measured = p.s.check(trial, None)
        if not measured["valid"] or measured["length_mm"] >= before - 1e-7:
            info["status"] = outcome = "local_rejection"
            continue
        check = audit([dict(name="seam", result=trial, score=measured), *choices[:2]])
        if not check["valid"] or check["verified"] != 3:
            info["status"] = outcome = "reference_rejection"
            info["errors"] = check["errors"][:2]
            continue
        require(close(check["length_mm"], before - pairs*gain), row["order"])
        info["status"] = outcome = "improved"
        chosen, final = angle, check
        break
    if final is None:
        final = audit(choices)
        require(final["valid"] and final["verified"] == 3
                and close(final["length_mm"], before), row["order"])
    require(close(final["area_mm2"], score["area_mm2"]), row["order"])
    saved = before - final["length_mm"] if chosen is not None else 0.
    return dict(order=row["order"], seed=int(row["seed"]), sha256=row["sha256"],
                status=outcome, marker_id=marker["marker_id"], mix=marker["mix"],
                layers=marker["layers"], multiplicity=pairs, remainder=odd,
                marker_mm=length, width_mm=width, angle_deg=chosen, angles=angles,
                length_before_mm=before, length_after_mm=final["length_mm"],
                saved_per_pair_mm=saved/pairs if pairs else 0., saved_mm=saved,
                saved_m2=saved*width/1e6, area_mm2=score["area_mm2"],
                u_before=score["utilization_pct"], u_after=final["utilization_pct"],
                verified=final["verified"], setup_s=ready-start, profile_s=profile_s,
                verify_s=verify_s, elapsed_s=monotonic()-start)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    root = cli.parse_args().root
    start = monotonic()
    use_reference(Path("original/checker.py"))
    meta = orjson.loads((root/"manifest.json").read_bytes())
    names = meta["orders"]
    require(meta["variants"] == ["overlap"] and meta["seeds"] == [223]
            and len(names) == len(set(names)) == 11
            and set(names) == {p.stem for p in Path("data/orders").glob("*.json")}, root)
    with (root/"cases.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    require(len(rows) == len(names) and {r["order"] for r in rows} == set(names)
            and all(r["arm"] == "overlap" and int(r["seed"]) == 223 for r in rows), root)
    cases = [probe(root, meta, row) for row in rows]
    area = math.fsum(r["area_mm2"] for r in cases)
    fabric = math.fsum(r["width_mm"]*r["length_before_mm"] for r in cases)
    saved = math.fsum(r["saved_m2"] for r in cases)
    old, new = 100*area/fabric, 100*area/(fabric - saved*1e6)
    summary = dict(kind="rigid_seams", seed=223, source_s=meta["seconds"],
                   checker="original_cache_off", checker_sha256=REFERENCE,
                   verified=sum(r["verified"] for r in cases), wins=sum(r["saved_mm"] > 0 for r in cases),
                   u_before=old, u_after=new, delta_pp=new-old, saved_m2=saved,
                   saved_mm=math.fsum(r["saved_mm"] for r in cases),
                   profile_s=math.fsum(r["profile_s"] for r in cases),
                   verify_s=math.fsum(r["verify_s"] for r in cases), elapsed_s=monotonic()-start,
                   orders=cases)
    print(json.dumps(summary, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
