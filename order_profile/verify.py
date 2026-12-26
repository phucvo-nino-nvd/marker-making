"""Audit local RUN_DIR/<variant>/<order>/<seconds>.json snapshots offline.

Run from the checkout root, e.g.
    python -m order_profile.verify RUN_DIR --variants b3 --orders IN51 --seconds 10 30

Each invocation replaces RUN_DIR/verified.json for the selected scope only.
An explicitly requested missing snapshot fails. With no selection we inspect
the available snapshots, which may be a subset of a running experiment.
Use --check-traces on completed cases in the same checkout to check input
bytes, publication times, counts and best scores against each trace.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from solver.cutting import checker


ORDERS = Path(__file__).resolve().parents[1] / "data" / "orders"
DEV3 = "dev3-105-pcs"
METRICS = ("length_mm", "area_mm2", "fabric_mm2", "utilization_pct")


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate JSON field")
    return data


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _layout(result):
    """Ignore serialization order and arbitrary marker/set IDs, retaining sets."""
    by_marker = defaultdict(lambda: defaultdict(list))
    for p in result["placements"]:
        # IDs can be either strings or ints. Keep their type when sorting.
        pid = p["piece_id"]
        by_marker[p["marker_id"]][p["set_id"]].append(
            (p["size"], type(pid).__name__, pid, tuple(map(tuple, p["vertices"])))
        )
    return tuple(sorted(
        (tuple(sorted(m["spreads"])),
         tuple(sorted(tuple(sorted(pieces)) for pieces in by_marker[m["marker_id"]].values())))
        for m in result["markers"]
    ))


def _verify_choice(choice, order_checker, seen):
    result, score = choice["result"], choice["score"]
    checked = order_checker.check(result, rotation="free", limits=None,
                                  elapsed_s=score["elapsed_s"])
    if not checked["valid"]:
        raise ValueError(", ".join(checked["errors"]))
    if score["valid"] is not True:
        raise ValueError("published score is not valid")
    for field in METRICS:
        value = score[field]
        if type(value) not in (int, float) or not math.isclose(
                value, checked[field], rel_tol=1e-12, abs_tol=1e-9):
            raise ValueError(f"published {field}={value!r}, measured {checked[field]!r}")
    layout = _layout(result)
    if layout in seen:
        raise ValueError("duplicate layout")
    seen.add(layout)
    return {k: checked[k] for k in (*METRICS, "products", "elapsed_s")}


def _verify_response(data, order_checker):
    reply = json.loads(data, object_pairs_hook=_unique)
    choices = reply["candidates"]
    if not isinstance(choices, list):
        raise ValueError("candidates must be a list")
    errors, valid, seen = [], {}, set()
    if reply.get("task", "order") != "order" or reply.get("rotation", "free") != "free":
        errors.append("expected task=order and rotation=free")
    if len(choices) != 3:
        errors.append(f"expected 3 candidates, found {len(choices)}")
    for i, choice in enumerate(choices):
        try:
            valid[i] = _verify_choice(choice, order_checker, seen)
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            errors.append(f"candidate {i}: {exc}")
    best = {}
    if valid:
        index = min(valid, key=lambda i: valid[i]["length_mm"])
        best = dict(best=index, **valid[index])
        published = reply.get("best", index)
        if type(published) is not int or published not in valid or not math.isclose(
                valid[published]["length_mm"], best["length_mm"], rel_tol=1e-12):
            errors.append("published best is not a shortest valid candidate")
    return dict(choices=len(choices), verified=len(valid), valid=not errors,
                errors=errors, **best)


def _check_trace(trace, row):
    for field, expected in (("variant", row["tag"]), ("order", row["sample"]),
                            ("input_sha256", row["input_sha256"]), ("rotation", "free")):
        if trace[field] != expected:
            raise ValueError(f"{field} does not match")
    point = trace["checkpoints"][str(row["seconds"])]
    row["ready_s"] = ready = point["s"]
    if type(ready) not in (float, int) or not (row["elapsed_s"] <= ready <= row["seconds"]):
        del row["ready_s"]
        raise ValueError("expected elapsed_s <= publication time <= checkpoint")
    if type(point["n"]) is not int or point["n"] != row["choices"]:
        raise ValueError("candidate count does not match")
    for field in METRICS:
        value = point["u" if field == "utilization_pct" else field]
        if type(value) not in (int, float) or not math.isclose(
                value, row[field], rel_tol=1e-12, abs_tol=1e-9):
            raise ValueError(f"{field} does not match")


def _case(folder, seconds, check_traces):
    """Reuse only consecutive byte-identical responses for this exact order."""
    sample = folder.name
    if seconds is None:
        seconds = sorted({int(p.stem) for p in folder.glob("*.json") if p.stem.isdecimal()})
    if not seconds:
        yield dict(tag=folder.parent.name, sample=sample, seconds=None, choices=0,
                   verified=0, valid=False, errors=["no numeric checkpoints found"])
        return
    try:
        source = (ORDERS / f"{sample}.json").read_bytes()
        order_checker = checker.Checker(json.loads(source, object_pairs_hook=_unique), cache=False)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        for second in seconds:
            yield dict(tag=folder.parent.name, sample=sample, seconds=second, choices=0,
                       verified=0, valid=False, errors=[f"input order: {exc}"])
        return
    previous = audit = trace = None
    source_sha = _sha(source)
    for second in seconds:
        row = dict(tag=folder.parent.name, sample=sample, seconds=second, input_sha256=source_sha)
        try:
            data = (folder / f"{second}.json").read_bytes()
            row["sha256"] = _sha(data)
            if data != previous:
                audit = _verify_response(data, order_checker)
                previous = data
            row.update(audit)
            if "elapsed_s" in row:
                row["after_checkpoint"] = row["elapsed_s"] > second
                if check_traces:
                    try:
                        if trace is None:
                            trace = json.loads((folder / "trace.json").read_bytes(), object_pairs_hook=_unique)
                        _check_trace(trace, row)
                    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
                        row.update(valid=False, errors=[*row["errors"], f"trace: {exc}"])
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError) as exc:
            row.update(choices=0, verified=0, valid=False, errors=[str(exc)])
        yield row


def _pool(rows):
    """Pool only fully verified triples. Expose denominators on partial runs."""
    valid = [row for row in rows if row["valid"]]
    area = math.fsum(row["area_mm2"] for row in valid)
    fabric = math.fsum(row["fabric_mm2"] for row in valid)
    return dict(valid_count=len(valid), invalid_count=len(rows) - len(valid),
                verified=sum(row["verified"] for row in rows),
                choices=sum(row["choices"] for row in rows),
                area_mm2=area, fabric_mm2=fabric,
                length_mm=math.fsum(row["length_mm"] for row in valid),
                utilization_pct=100 * (area / fabric) if fabric else None)


def verify(run_dir, variants=None, orders=None, seconds=None, check_traces=False):
    rows, errors = [], []
    if checker.EPS != 0.01:
        raise ValueError(f"unexpected geometry tolerance: {checker.EPS} mm")
    if not run_dir.is_dir():
        raise ValueError(f"run directory does not exist: {run_dir}")
    for name in (variants or []) + (orders or []):
        if not name or name in (".", "..") or Path(name).name != name:
            raise ValueError(f"expected a directory name: {name!r}")
    if seconds is not None:
        seconds = sorted(set(seconds))
    tags = variants or [p.name for p in run_dir.iterdir() if p.is_dir() and
                        any(f.stem.isdecimal() for f in p.glob("*/*.json"))]
    for tag in sorted(set(tags)):
        folder = run_dir / tag
        names = orders or [p.name for p in folder.glob("*") if p.is_dir() and (
            (ORDERS / f"{p.name}.json").exists() or any(f.stem.isdecimal() for f in p.glob("*.json")))]
        if not names:
            errors.append(f"{tag}: no matching orders")
        for name in sorted(set(names)):
            rows.extend(_case(folder / name, seconds, check_traces))
    if not rows:
        errors.append("no matching snapshots")
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["tag"], row["seconds"]].append(row)
    summary = [
        dict(tag=tag, seconds=second, pooled=_pool(group),
             without_dev3=_pool([row for row in group if row["sample"] != DEV3]))
        for (tag, second), group in grouped.items()
    ]
    code = Path(checker.__file__).read_bytes()
    return dict(checked=datetime.now(timezone.utc).isoformat(),
                checker_sha256=_sha(code), checker_lf_sha256=_sha(code.replace(b"\r\n", b"\n")),
                tolerance_mm=checker.EPS, rotation="free", limits=None, cache=False,
                check_traces=check_traces,
                valid=not errors and all(row["valid"] for row in rows), errors=errors,
                verified=sum(row["verified"] for row in rows),
                choices=sum(row["choices"] for row in rows), rows=rows, summary=summary)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--variants", nargs="+")
    parser.add_argument("--orders", nargs="+")
    parser.add_argument("--seconds", nargs="+", type=int)
    parser.add_argument("--check-traces", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = verify(**vars(args))
        path = args.run_dir / "verified.json"
        path.write_text(json.dumps(report, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"{path}: {report['verified']}/{report['choices']} verified, "
          f"{sum(not row['valid'] for row in report['rows'])}/{len(report['rows'])} invalid snapshots")
    return int(not report["valid"])


if __name__ == "__main__":
    raise SystemExit(main())
