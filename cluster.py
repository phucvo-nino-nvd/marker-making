"""Search periodic pairs of one polygon. Run: python cluster.py input.json piece2"""

import argparse
import json
import math
import sys
import time

import numpy as np
import shapely as sh
from shapely.affinity import scale, translate

SEPARATION = 1.001  # 1 mm cutting gap plus a rounding margin.


def forbidden_regions(p):
    """Translations causing conflict with P for copies of P and of -P respectively."""
    if p.equals(p.convex_hull):
        t = sh.get_coordinates(p)[None, :-1]
    else:
        triangles = sh.constrained_delaunay_triangles(p)
        t = sh.get_coordinates(triangles).reshape(-1, 4, 2)[:, :3]
    regions = []
    for sign in (-1, 1):
        chunks = []
        for start in range(0, len(t), 16):
            a = t[start:start + 16, None, :, None]
            points = a + sign * t[None, :, None, :]
            hulls = sh.convex_hull(sh.multipoints(points.reshape(-1, t.shape[1] ** 2, 2)))
            chunks.append(sh.union_all(hulls))
        region = sh.union_all(chunks).buffer(SEPARATION, quad_segs=32)
        sh.prepare(region)
        regions.append(region)
    return regions


def first_conflict(pair, dx, offset, dy, blocked):
    """Return a colliding lattice index, including diagonals and nonadjacent rows."""
    left, bottom, right, top = pair.bounds
    reach = right - left + SEPARATION
    # Opposite shifts give the same distance. Center each row on its nearest copy.
    rows = math.floor((top - bottom + SEPARATION) / dy)
    cols = math.ceil(reach / dx)
    i, j = np.mgrid[-cols:cols+1, :rows+1]
    i -= np.rint(j * offset / dx).astype(int)
    x, y = i * dx + j * offset, j * dy
    near = (np.abs(x) <= reach) & ((j > 0) | (i > 0))
    hit = np.flatnonzero(near & blocked(x, y))
    if len(hit):
        return i.flat[hit[0]], j.flat[hit[0]]
    for a, b in zip(*np.nonzero(near)):
        if pair.distance(translate(pair, x[a, b], y[a, b])) < SEPARATION:
            return i[a, b], j[a, b]
    return None


def grid_search(vertices):
    """Return the best straight and unrestricted grids sampled, in mm.

    Center P on its bounding box. Each cell contains P and -P + pair_shift.
    Repeat with u=(dx,0) and v=(offset,dy).
    """
    p = sh.Polygon(vertices)
    if not p.is_valid or p.is_empty or p.interiors:
        raise ValueError("Expected one valid simple polygon")
    x0, y0, x1, y1 = p.bounds
    p = translate(p, -(x0 + x1) / 2, -(y0 + y1) / 2)
    flipped = scale(p, -1, -1, origin=(0, 0))
    same, opposite = forbidden_regions(p)
    # Round buffer chords lie slightly inside the true clearance circle.
    edge = opposite.buffer(SEPARATION * (1 / math.cos(math.pi / 128) - 1) + 1e-8).exterior
    shifts = sh.get_coordinates(sh.line_interpolate_point(edge, np.arange(48) / 48, normalized=True))
    w, h = x1 - x0 + SEPARATION + 1e-8, y1 - y0 + SEPARATION + 1e-8
    shifts = [t for t in np.vstack(([w, 0], [0, h], shifts))
              if p.distance(translate(flipped, *t)) >= SEPARATION]
    area = 2 * p.area

    def search(t, axes, straight, limit):
        tx, ty = t
        # A cross-pair collision is possible at either t + shift or t - shift.
        def blocked(x, y):
            return (sh.contains_xy(same, x, y) | sh.contains_xy(opposite, tx + x, ty + y)
                    | sh.contains_xy(opposite, tx - x, ty - y))

        xs, fractions, ys = axes
        xs = xs[(xs > 0) & ~blocked(xs, 0)]
        if straight:
            fractions = [0.]
        dx, frac, dy = np.meshgrid(xs, fractions, ys, indexing="ij")
        cell = dx * dy
        keep = (cell >= area) & (cell < limit)
        dx, dy, cell = dx[keep], dy[keep], cell[keep]
        off = dx * ((frac[keep] + .5) % 1 - .5)
        # Cheap rejection only. Never infer feasibility from nearest neighbors.
        keep = ~blocked(off, dy) & ~blocked(off - np.copysign(dx, off), dy)
        ids = np.flatnonzero(keep)
        if not len(ids):
            return None
        pair = sh.MultiPolygon([p, translate(flipped, tx, ty)])
        order = np.lexsort((off[ids], np.abs(off[ids]), dx[ids], cell[ids]))
        remaining = ids[order]
        while len(remaining):
            k = remaining[0]
            conflict = first_conflict(pair, dx[k], off[k], dy[k], blocked)
            if conflict is None:
                return cell[k], dx[k], off[k], dy[k], tx, ty
            # A distant collision often rules out many other thin-piece grids.
            i, j = conflict
            rest = remaining[1:]
            remaining = rest[~blocked(i * dx[rest] + j * off[rest], j * dy[rest])]

    # shortcut: finite grid at fixed orientation; refine more basins for narrow pockets.
    steps = np.array([w / 24, 1 / 32, h / 24])
    axes = (np.arange(1, 49) * steps[0], np.arange(-16, 16) * steps[1],
            np.arange(1, 49) * steps[2])
    results = {}
    best = None
    for name, straight in (("straight", True), ("grid", False)):
        for t in shifts:
            candidate = search(t, axes, straight, best[0] if best else math.inf)
            if candidate:
                best = candidate
        if best is None:
            raise ValueError("No feasible grid found")
        for divisor in (8, 64):
            _, dx, offset, dy, tx, ty = best
            local = [center + np.arange(-8, 9) * step / divisor
                     for center, step in zip((dx, offset / dx, dy), steps)]
            best = search((tx, ty), local, straight, best[0]) or best
        cell, dx, offset, dy, tx, ty = best
        results[name] = dict(pair_shift=[tx, ty], dx=dx, offset=offset, dy=dy, density=area / cell)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input")
    parser.add_argument("piece_id")
    args = parser.parse_args()
    with open(args.input) as f:
        pieces = json.load(f)["pieces"]
    piece = next((p for p in pieces if p["id"] == args.piece_id), None)
    if not piece or "vertices" not in piece:
        parser.error("Select a polygon by its piece ID")
    start = time.perf_counter()
    print(json.dumps(grid_search(piece["vertices"]), indent=2))
    print(f"{args.piece_id}: {time.perf_counter() - start:.3f}s", file=sys.stderr)
