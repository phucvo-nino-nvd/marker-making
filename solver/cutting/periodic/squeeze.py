"""Tighten the seams between assembled bands, keeping the piece counts fixed."""

import math
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import shapely
from shapely.affinity import translate
from shapely.errors import GEOSException
from shapely.geometry import Polygon, box
from shapely.geometry.polygon import orient

from .assembly import conflicts, drawn
from .pricing import native

WINDOW = 1700.0
NEIGHBORS = 160


def sweep(polys, dx):
    """Extrude each non-horizontal edge along the strip to fill the shadow of its piece."""
    parts = [Polygon(p) for p in polys]
    shift = np.array([dx, 0.0])
    for p in polys:
        q = np.roll(p, -1, axis=0)
        mask = np.abs(p[:, 1] - q[:, 1]) > 1e-9
        a, b = p[mask], q[mask]
        parts.extend(shapely.polygons(np.stack((a, b, b + shift, a + shift), axis=1)))
    return shapely.union_all(shapely.buffer(parts, 0.0))


def solid(g):
    """Fill any holes in the largest polygon to make a simple native piece."""
    if g.geom_type != "Polygon":
        g = max((p for p in g.geoms if p.geom_type == "Polygon"), key=lambda p: p.area)
    return orient(Polygon(g.exterior), 1.0)


def window(o, rows, i, j, length, seed, deadline, stop):
    """Fold both neighbors into one full-width divider on a ring with free pieces i:j."""
    if stop() or deadline - time.monotonic() < 0.15:
        return None
    lo = max(0.0, rows[i][1] - 2600.0) if i else 0.0
    hi = min(length, rows[j - 1][1] + o.w[rows[j - 1][0]] + 2600.0) if j < len(rows) else length
    before = [r for r in rows[max(i - NEIGHBORS, 0) : i] if r[1] + o.w[r[0]] > lo]
    after = [r for r in rows[j : j + NEIGHBORS] if r[1] < hi]
    # Bound the number of edge quadrilaterals in each GEOS union.
    if sum(len(o.poly[r[0]]) for r in before + after) > 30000:
        return None
    reach = max(6000.0, hi - lo + 20.0)
    left = box(lo - reach, 0, lo, o.W)
    right = box(hi, 0, hi + reach, o.W)
    if before:
        left = left.union(sweep([drawn(o, *r) for r in before], -reach))
    if after:
        right = right.union(sweep([drawn(o, *r) for r in after], reach))
    if stop() or time.monotonic() >= deadline:
        return None

    inset = min(0.5, o.W / 4)
    ys = np.linspace(inset, o.W - inset, 400)
    slices = shapely.box(lo - reach, ys - 0.01, hi + reach, ys + 0.01)
    ra = shapely.bounds(shapely.intersection(left, slices))[:, 2]
    lb = shapely.bounds(shapely.intersection(right, slices))[:, 0]
    if not (ra - lb).max() <= 1.0:
        return None
    initial = float(lb.max() - ra.min()) + 10.0
    divider = left.intersection(translate(right, -initial))
    if divider.is_empty or divider.geom_type != "Polygon":
        return None
    # Clearance removes nearly duplicate vertices at native f32 precision.
    divider = solid(
        divider.buffer(0.06, join_style=2)
        .simplify(0.05)
        .intersection(box(lo - reach, 0, hi + reach, o.W))
    )
    x0, y0, _, top = divider.bounds
    if not top - y0 >= o.W - 0.5:
        return None
    outline = np.asarray(divider.exterior.coords)[:-1]
    # Match the winding of the input pieces.
    if sum(1 if shapely.is_ccw(Polygon(p).exterior) else -1 for p in o.poly[:3]) <= 0:
        outline = outline[::-1]

    free = rows[i:j]
    counts = np.bincount([r[0] for r in free], minlength=o.T + 1)
    counts[o.T] = 1
    # The initial ring gives both sides of the divider 4 mm of slack.
    request = {
        "W": o.W,
        "seconds": 9.0,
        "seed": seed,
        "shapes": o.poly + [outline.tolist()],
        "kin": o.kin + [max(o.kin) + 1],
        "value": np.r_[o.flat, divider.area / o.W],
        "cap": counts,
        "start": [(o.T, 0.0, y0, 0)] + [(t, x - x0 + 4.0, y, a) for t, x, y, a in free],
        "period": initial + 8.0,
        "max_items": len(free) + 1,
        "hot": 0.002,
        "keep": True,
    }
    if stop() or deadline - time.monotonic() < 0.15:
        return None
    results = native(request, "--price", deadline - 0.04)
    if not results or stop() or time.monotonic() >= deadline:
        return None
    best = min(results, key=lambda r: r["period"])
    period, pieces = best["period"], best["pieces"]
    if not 0 < period <= initial - 0.02 or len(pieces) != len(free) + 1:
        return None
    if sorted(t for t, *_ in pieces) != sorted(r[0] for r in free) + [o.T]:
        return None
    xc = next(x for t, x, y, a in pieces if t == o.T)
    new = []
    for t, x, y, a in pieces:
        if a not in (0, 180) or not (math.isfinite(x) and math.isfinite(y)):
            return None
        if t == o.T:
            continue
        x += x0 - xc
        # Unwrap the periodic image nearest the gap at an interior point of the piece.
        q = Polygon(drawn(o, t, x, y, a)).representative_point()
        k = min(np.searchsorted(ys, q.y), len(ys) - 1)
        mid = (ra[k] + lb[k] - initial + period) / 2
        new.append((t, x + period * round((mid - q.x) / period), y, a))
    delta = period - initial
    near = before + [
        (t, x + delta, y, a) for t, x, y, a in rows[j : j + NEIGHBORS] if x + delta < hi
    ]
    if any(conflicts(o, new, near)):
        return None
    return new, delta


def shorten(o, rows, spots, workers, deadline, stop):
    """Run up to two staggered passes. Discard work on cancellation or timeout."""
    if len(spots) == 0 or len(rows) < 6 or stop() or time.monotonic() >= deadline:
        return rows

    def center(row):
        return row[1] + o.w[row[0]] / 2

    current = sorted(rows, key=center)
    spots = sorted(spots)
    workers = max(1, workers)
    changed = False
    with ThreadPoolExecutor(workers) as executor:
        for step in range(2):
            positions = np.array([center(r) for r in current])
            length = max(x + o.w[t] for t, x, _, _ in current)
            jobs = []
            last = -math.inf
            for m in spots[step:]:
                if m - last < WINDOW + 2700.0:
                    continue
                i, j = np.searchsorted(positions, [m - WINDOW / 2, m + WINDOW / 2])
                if 6 <= j - i <= 255:
                    jobs.append((i, j))
                    last = m
            wins = []
            for start in range(0, len(jobs), workers):
                now = time.monotonic()
                waves = math.ceil((len(jobs) - start) / workers)
                # Short budgets can still polish the starting layout. Allow at least
                # one batch when there is too little time to cover every seam.
                remaining = deadline - now - 0.05
                if remaining < 0.3 or stop():
                    break
                seconds = min(9.25, remaining, max(0.75, remaining / (waves * (2 - step))))
                futures = {
                    (i, j): executor.submit(
                        window, o, current, i, j, length, o.rng.getrandbits(40), now + seconds, stop
                    )
                    for i, j in jobs[start : start + workers]
                }
                for (i, j), future in futures.items():
                    try:
                        result = future.result()
                    except (GEOSException, ValueError, TypeError, LookupError, ArithmeticError):
                        continue
                    if result:
                        wins.append((i, j, *result))
            # Apply disjoint windows from right to left so each shift also moves later wins.
            for i, j, new, delta in reversed(wins):
                if stop() or time.monotonic() >= deadline:
                    return rows
                threshold = center(current[i]) + WINDOW
                spots = [m + delta if m > threshold else m for m in spots]
                current[i:] = new + [(t, x + delta, y, a) for t, x, y, a in current[j:]]
                changed = True
            if stop() or time.monotonic() >= deadline:
                return rows
            if wins:
                current.sort(key=center)
    return current if changed and not stop() and time.monotonic() < deadline else rows
