import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import shapely
from shapely.errors import GEOSException
from shapely.geometry import Point, Polygon

G = 1.0
EPS = 1e-6


def fit(src, dst):
    p = np.asarray(src, float) @ [1, 1j]
    q = np.asarray(dst, float) @ [1, 1j]
    pc, qc = p - p.mean(), q - q.mean()
    z = np.sum(np.conj(pc) * qc)
    fitted = q.mean() + z / abs(z) * pc
    return np.abs(fitted - q).max(), np.c_[fitted.real, fitted.imag]


def set_area(inp):
    return sum(
        p["quantity"] * (math.pi * p["radius"] ** 2 if "radius" in p else Polygon(p["vertices"]).area)
        for p in inp["pieces"]
    )


def check(inp, out, *, a_set=None):
    L, W = inp["L"], inp["W"]
    if not isinstance(out, dict) or not isinstance(out.get("placements"), list):
        return invalid(inp, "expected a placements list")
    types = {p["id"]: p for p in inp["pieces"]}
    if a_set is None:
        a_set = set_area(inp)
    need = Counter({k: p["quantity"] for k, p in types.items()})
    placements = out["placements"]
    errors, shapes, owner, counts = [], [], [], {}

    for i, pl in enumerate(placements):
        sid = pl.get("set_id") if isinstance(pl, dict) else None
        try:
            t = types[pl["piece_id"]]
            if not isinstance(sid, int) or isinstance(sid, bool) or sid < 0:
                raise ValueError("set_id must be a non-negative integer")
            counts.setdefault(sid, Counter())[pl["piece_id"]] += 1
            if "radius" in t:
                c = np.asarray(pl["center"], float)
                if c.shape != (2,) or not np.isfinite(c).all():
                    raise ValueError("bad center")
                r = t["radius"]
                if c.min() - r < -EPS or c[0] + r > L + EPS or c[1] + r > W + EPS:
                    raise ValueError("outside fabric")
                shapes.append((Point(c), r))
            else:
                q = np.asarray(pl["vertices"], float)
                if q.shape != (len(t["vertices"]), 2) or not np.isfinite(q).all():
                    raise ValueError("vertex count mismatch")
                dev, f = fit(t["vertices"], q)
                if dev > EPS:
                    raise ValueError(f"not a rigid copy (deviation {dev:.3g})")
                if f.min() < -EPS or f[:, 0].max() > L + EPS or f[:, 1].max() > W + EPS:
                    raise ValueError("outside fabric")
                shapes.append((Polygon(f), 0.0))
            owner.append(i)
        except (KeyError, TypeError, ValueError) as e:
            errors.append(f"placement {i}: {type(e).__name__} {e}")

    b = np.reshape([np.add(g.bounds, [-r - G, -r - G, r + G, r + G]) for g, r in shapes], (-1, 4))
    boxes = shapely.box(b[:, 0], b[:, 1], b[:, 2], b[:, 3])
    for a, b in shapely.STRtree(boxes).query(boxes, predicate="intersects").T:
        if a < b and (d := shapes[a][0].distance(shapes[b][0]) - shapes[a][1] - shapes[b][1]) < G - EPS:
            errors.append(f"placements {owner[a]},{owner[b]}: gap {d:.6f} < {G}")

    for sid, c in counts.items():
        if c != need:
            errors.append(f"set {sid}: incomplete or extra pieces")

    n = 0 if errors else len(counts)
    return {
        "valid": not errors,
        "n": n,
        "WA": L * W - n * a_set,
        "utilization": n * a_set / (L * W),
        "errors": errors,
    }


def invalid(inp, reason):
    return {"valid": False, "n": 0, "WA": inp["L"] * inp["W"], "utilization": 0.0, "errors": [reason]}


def check_file(inp, path, *, a_set=None):
    try:
        return check(inp, json.loads(Path(path).read_text()), a_set=a_set)
    except (OSError, ValueError, TypeError, OverflowError, LookupError, RecursionError, GEOSException) as exc:
        return invalid(inp, str(exc))


if __name__ == "__main__":
    inp = json.loads(Path(sys.argv[1]).read_text())
    print(json.dumps(check_file(inp, sys.argv[2]), indent=1))
