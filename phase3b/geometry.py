"""Experimental CPU-04 overlap check. The audit uses the original checker."""
from functools import cached_property, lru_cache
import math

import numpy as np
import shapely

from solver.cutting.checker import _TOL


class _Piece:
    """Lazy data for one immutable polygon in one invocation."""

    def __init__(self, polygon):
        self.polygon = polygon
        self.bounds = polygon.bounds

    @cached_property
    def witness(self):
        return self.polygon.representative_point()

    @cached_property
    def boundary(self):
        return self.polygon.boundary

    @cached_property
    def triangles(self):
        return shapely.get_parts(shapely.constrained_delaunay_triangles(self.polygon))

    @cached_property
    def tree(self):
        return shapely.STRtree(self.triangles)


def _too_deep(a, b):
    """Keep checker._too_deep's ordered pair and all its exact predicates."""
    ax, ay, bx, by = a.bounds
    cx, cy, dx, dy = b.bounds
    if min(bx-cx, dx-ax, by-cy, dy-ay) <= _TOL:
        return False
    for inner, outer in ((a, b), (b, a)):
        witness = inner.witness
        if outer.polygon.contains(witness) and outer.boundary.distance(witness) > _TOL:
            return True
    left, right = a.triangles, b.triangles
    i, j = b.tree.query(left, predicate="dwithin", distance=_TOL)
    if not len(i):
        raise ValueError("Không thể xác nhận độ chồng lấn.")
    va = shapely.get_coordinates(left[i]).reshape(-1, 4, 2)[:, :3]
    vb = shapely.get_coordinates(right[j]).reshape(-1, 4, 2)[:, :3]
    diff = (va[:, :, None] - vb[:, None, :]).reshape(-1, 9, 2)
    obstacle = shapely.union_all(shapely.convex_hull(shapely.multipoints(diff)))
    origin = shapely.Point(0, 0)
    if obstacle.contains(origin) and origin.distance(obstacle.boundary) <= _TOL:
        return False

    # A nearly parallel contact can round away from the origin. Retain the
    # full polygon distance after a rigid shift, including the ulp guard.
    guard = 32 * math.ulp(max(map(abs, (*a.bounds, *b.bounds, 1.))))
    shift = 1e-7
    if guard < shift:
        coords = shapely.get_coordinates(b.polygon)
        for v in ((shift, 0), (-shift, 0), (0, shift), (0, -shift)):
            moved = shapely.Polygon(coords + v)
            if moved.is_valid and a.polygon.distance(moved) > guard:
                return False
    return True


def check_overlap(polygons, labels):
    """Batch the original DE-9IM query and recycle at most 64 piece records."""
    if len(polygons) < 2:
        return
    geoms = np.asarray(polygons, dtype=object)
    tree = shapely.STRtree(geoms)

    # The fixed input array owns each polygon throughout this call. A slot
    # identifies the very same object without hashing or rounding coordinates.
    @lru_cache(maxsize=64)
    def piece(index):
        return _Piece(geoms[index])

    for start in range(0, len(geoms), 64):
        i, j = tree.query(geoms[start:start + 64])
        i += start
        mask = i < j
        i, j = i[mask], j[mask]
        if not len(i):
            continue
        hits = shapely.relate_pattern(geoms[i], geoms[j], "T********")
        for u, v in zip(i[hits], j[hits]):
            if _too_deep(piece(u), piece(v)):
                raise ValueError(f"{labels[u]} chồng lên {labels[v]} quá 0,01 mm.")
