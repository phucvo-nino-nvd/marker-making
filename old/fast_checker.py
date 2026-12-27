"""Optional candidate checks for bench11. Final decisions stay in final_checker.

Port of the geometry cache and clearance certificate from 3C (d1fe6d6).
The reference module has no overlap hook. Override only the geometry pass
here so that audits and concurrent reference checks cannot see any changes.
"""

import marshal
import math

import numpy as np
import shapely
from shapely.errors import GEOSException

import final_checker as reference


_CACHE_CAPACITY = 160
_CACHE_KEY_LIMIT = 1 << 20
_CACHE_KEY_BUDGET = 32 << 20


def _shift_separates(a, b):
    """The reference checker's last-resort rigid translation certificate."""
    guard = 32 * math.ulp(max(map(abs, (*a.bounds, *b.bounds, 1.))))
    shift = 1e-7
    if guard < shift:
        coords = shapely.get_coordinates(b)
        for v in ((shift, 0), (-shift, 0), (0, shift), (0, -shift)):
            moved = shapely.Polygon(coords + v)
            if moved.is_valid and a.distance(moved) > guard:
                return True
    return False


def _too_deep(a, b):
    # Preserve the reference's axis and containment decisions before trying
    # clearance. Tiny area alone cannot rule out a contained thin piece.
    ax, ay, bx, by = a.bounds
    cx, cy, dx, dy = b.bounds
    if min(bx-cx, dx-ax, by-cy, dy-ay) <= reference._TOL:
        return False
    for inner, outer in ((a, b), (b, a)):
        witness = inner.representative_point()
        if outer.contains(witness) and outer.boundary.distance(witness) > reference._TOL:
            return True
    try:
        if _shift_separates(a, b):
            return False
    except (GEOSException, ValueError, ArithmeticError):
        pass
    # Inconclusive or failed clearance must still undergo the original test.
    return reference._too_deep(a, b)


def _check_overlap(polygons, labels):
    if len(polygons) < 2:
        return
    geoms = np.asarray(polygons, dtype=object)
    tree = shapely.STRtree(geoms)
    for start in range(0, len(geoms), 64):
        i, j = tree.query(geoms[start:start + 64])
        i += start
        mask = i < j
        i, j = i[mask], j[mask]
        if not len(i):
            continue
        hits = shapely.relate_pattern(geoms[i], geoms[j], "T********")
        for u, v in zip(i[hits], j[hits]):
            if _too_deep(geoms[u], geoms[v]):
                raise ValueError(f"{labels[u]} chồng lên {labels[v]} quá 0,01 mm.")


class FastChecker(reference.Checker):
    """One catalogue shared by the lanes of a single order."""

    def __init__(self, inp):
        super().__init__(inp)
        self._cache_bytes = 0

    def _positions(self, mid, records):
        # Full typed keys, never digests. The caller rechecks set membership,
        # rotation, locks and table limits even on a geometry hit.
        key = marshal.dumps([(r[2], r[3], r[5]) for r in records])
        cacheable = len(key) <= _CACHE_KEY_LIMIT
        if cacheable:
            with self._lock:
                if key in self._cache:
                    self._cache.move_to_end(key)
                    return self._cache[key]

        labels, shapes, angles = [], [], []
        for _, sid, size, pid, copy, points in records:
            label = f"Sơ đồ {mid} · bộ {sid} · {size} · {pid} #{copy+1}"
            pattern = self.patterns[size, pid]
            pts = reference._vertices(points, label, len(pattern.offsets))
            angles.append(pattern.angle(pts, label))
            labels.append(label)
            shapes.append(pts)
        owner = np.repeat(np.arange(len(shapes)), [len(v) for v in shapes])
        rings = shapely.linearrings(np.concatenate(shapes), indices=owner)
        polygons = shapely.polygons(rings)
        areas = shapely.area(polygons)
        bad = np.flatnonzero(~shapely.is_valid(polygons) | (areas <= 0) | ~np.isfinite(areas))
        if bad.size:
            raise ValueError(f"{labels[bad[0]]} có đường viền không hợp lệ.")
        boxes = shapely.bounds(polygons)
        outside = np.flatnonzero((boxes[:, :2].min(axis=1) < -reference._TOL)
                                 | (boxes[:, 3] > self.width + reference._TOL))
        if outside.size:
            raise ValueError(f"{labels[outside[0]]} vượt biên vải.")
        _check_overlap(polygons, labels)
        positions = tuple(zip(angles, boxes[:, 0].tolist(), boxes[:, 1].tolist(), boxes[:, 2].tolist()))
        if cacheable:
            with self._lock:
                # Another lane may have inserted this key during the GEOS work.
                if key not in self._cache:
                    self._cache[key] = positions
                    self._cache_bytes += len(key)
                    while len(self._cache) > _CACHE_CAPACITY or self._cache_bytes > _CACHE_KEY_BUDGET:
                        evicted, _ = self._cache.popitem(last=False)
                        self._cache_bytes -= len(evicted)
        return positions
