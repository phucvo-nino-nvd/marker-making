"""Independent checker for the IU Cutting Plan final. All geometry is in mm."""

import argparse
import json
import marshal
import math
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

import numpy as np
import shapely
from shapely.errors import GEOSException

SIZES = ("S", "M", "L", "XL")
EPS = 0.01
# Keep equality inclusive despite binary64 cancellation at the mm scale.
_TOL = EPS + 1e-10
_BAD_DATA = (ValueError, TypeError, LookupError, ArithmeticError, RecursionError, GEOSException)


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _int(value, minimum=0):
    return type(value) is int and value >= minimum


def _utilization(area, fabric):
    _require(0 < area < math.inf and 0 < fabric < math.inf, "Diện tích không hợp lệ.")
    value = 100 * (area / fabric)
    _require(math.isfinite(value), "Hiệu suất vượt phạm vi số thực.")
    return value


def _mix(counts, name):
    _require(isinstance(counts, dict) and all(
        k in SIZES and _int(v) for k, v in counts.items()
    ) and any(counts.values()), f"{name} cần số bộ nguyên không âm theo cỡ S, M, L, XL và ít nhất một bộ.")
    return {k: counts.get(k, 0) for k in SIZES}


def _vertices(points, label, count=None):
    _require(isinstance(points, (list, tuple)) and len(points) >= 3
             and (count is None or len(points) == count),
             f"{label} sai số đỉnh" + (f", cần {count}." if count else ", cần tối thiểu 3."))
    for pt in points:
        if (type(pt) not in (list, tuple) or len(pt) != 2
                or type(pt[0]) not in (int, float) or type(pt[1]) not in (int, float)):
            raise ValueError(f"{label} cần các đỉnh [x, y] có tọa độ dạng số.")
    try:
        coords = np.asarray(points, dtype=np.float64)
    except OverflowError as exc:
        raise ValueError(f"{label} có tọa độ quá lớn.") from exc
    if not np.isfinite(coords).all():
        raise ValueError(f"{label} cần các đỉnh [x, y] có tọa độ hữu hạn.")
    return coords


def _identity(obj, field):
    size, pid = obj.get("size"), obj.get(field)
    _require(size in SIZES, "Cỡ phải là S, M, L hoặc XL.")
    _require((isinstance(pid, str) and pid.strip()) or type(pid) is int,
             f"Tên chi tiết {field} bị thiếu hoặc sai kiểu.")
    if isinstance(pid, str):
        pid.encode("utf-8")  # reject lone surrogate escapes before printing or export
    return size, pid


def _limits(limits):
    fields = ("max_layers", "max_sets", "max_length_mm")
    if limits is None:
        limits = {}
    _require(isinstance(limits, dict) and limits.keys() <= set(fields), "Giới hạn không hợp lệ.")
    out = []
    for field in fields:
        v = limits.get(field)
        if v is None or v == "":
            out.append(math.inf)
            continue
        if field == "max_length_mm":
            _require(_number(v) and v > 0, "Chiều dài bàn cắt phải dương và hữu hạn.")
        else:
            _require(_int(v, 1), f"{field} phải là số nguyên dương.")
        out.append(v)
    return out


def _locks(constraints, rotation):
    if constraints is None:
        return {}
    _require(isinstance(constraints, list), "Cần một danh sách khóa chi tiết.")
    locks = {}
    for row in constraints:
        _require(isinstance(row, dict) and row.keys() <= {
            "marker_id", "set_id", "size", "piece_id", "copy", "angle", "x", "y"
        }, "Khóa chi tiết sai cấu trúc.")
        mid, sid, copy = row.get("marker_id"), row.get("set_id"), row.get("copy")
        _require(all(_int(k) for k in (mid, sid, copy)), "Mã sơ đồ, bộ và bản sao phải là số nguyên không âm.")
        key = mid, sid, *_identity(row, "piece_id"), copy
        _require(key not in locks, f"Trùng khóa chi tiết {key}.")
        angle = row.get("angle")
        if rotation == "any":
            _require(_number(angle) and 0 <= angle < 360, "Góc khóa phải từ 0° đến dưới 360°.")
        else:
            _require(_number(angle) and angle in (0, 180), "Góc khóa phải là 0° hoặc 180°.")
        if "x" in row or "y" in row:
            _require(_number(row.get("x")) and _number(row.get("y")), "Khóa vị trí cần cả x và y hữu hạn.")
        locks[key] = row
    return locks


@dataclass
class _Pattern:
    offsets: np.ndarray
    far: int
    area: float

    def angle(self, placed, label, continuous=False):
        """Check Q_i - sign * P_i against a single translation, in vertex order."""
        rel = placed - placed[0]
        if continuous:
            # A reflection reverses winding even on a strip thinner than EPS.
            def ccw(v):
                return v[:-1, 0] @ v[1:, 1] > v[:-1, 1] @ v[1:, 0]
            _require(ccw(rel) == ccw(self.offsets), f"{label} bị lật hoặc sai thứ tự đỉnh.")
        sign = 1 if rel[self.far] @ self.offsets[self.far] >= 0 else -1
        delta = rel - sign * self.offsets
        # A single translation covering every point is a cheap certificate.
        # Borderline rounding needs an existence test rather than privileging Q_0.
        if np.square(delta).sum(axis=1).max() > _TOL * _TOL:
            if np.max(np.abs(delta)) > 2 * _TOL or not (
                shapely.minimum_bounding_radius(shapely.MultiPoint(delta)) <= _TOL
            ):
                if continuous:
                    return self.fit_angle(rel, label)
                raise ValueError(f"{label} sai hình, thứ tự đỉnh hoặc góc xoay 0°/180°.")
        return 0 if sign == 1 else 180

    def rotation_error(self, rel, radians):
        """Smallest possible maximum vertex error at this precise angle."""
        c, s = math.cos(radians), math.sin(radians)
        delta = rel - self.offsets @ np.array([[c, s], [-s, c]])
        if np.max(np.abs(delta)) <= _TOL:
            error = math.sqrt(np.square(delta).sum(axis=1).max())
            if error <= _TOL:
                return error
        # The translation can be anywhere in the intersection of the
        # tolerance disks. Its minimax error is the enclosing circle radius.
        return float(shapely.minimum_bounding_radius(shapely.MultiPoint(delta)))

    def fit_angle(self, rel, label):
        """Least-squares proper rotation of corresponding centered vertices."""
        p = self.offsets - self.offsets.mean(axis=0)
        q = rel - rel.mean(axis=0)
        dot = np.sum(p * q)
        cross = p[:, 0] @ q[:, 1] - p[:, 1] @ q[:, 0]
        theta = math.atan2(cross, dot)
        if self.rotation_error(rel, theta) > _TOL:
            # Rounding can put a single vertex just outside the least-squares
            # fit. Search the short arc where the RMS error still permits a fit.
            c, s = math.cos(theta), math.sin(theta)
            residual = q - p @ np.array([[c, s], [-s, c]])
            slack = len(p) * _TOL**2 - np.square(residual).sum()
            message = f"{label} sai hình, thứ tự đỉnh hoặc góc xoay."
            strength = math.hypot(cross, dot)
            _require(slack >= 0 and strength > 0, message)
            arc = 2 * math.asin(math.sqrt(min(1., slack / (4 * strength))))
            lo, hi = theta - arc, theta + arc
            for _ in range(48):
                left, right = (2*lo + hi) / 3, (lo + 2*hi) / 3
                if self.rotation_error(rel, left) < self.rotation_error(rel, right):
                    hi = right
                else:
                    lo = left
            theta = (lo + hi) / 2
            _require(self.rotation_error(rel, theta) <= _TOL, message)
        angle = math.degrees(theta) % 360.0
        return angle if angle < 360.0 else 0.0


def _too_deep(a, b):
    """Is it impossible to separate these intersecting interiors by <= EPS mm?

    Each pair of triangles forbids the Minkowski difference A_i - B_j for
    translations of B. Only obstacles meeting the tolerance disk matter.
    This rare path also detects containment of arbitrarily thin pieces.
    """
    ax, ay, bx, by = a.bounds
    cx, cy, dx, dy = b.bounds
    if min(bx-cx, dx-ax, by-cy, dy-ay) <= _TOL:
        return False  # axis-aligned translation certificate
    # Containment or a gross overlap usually has a short certificate as well.
    for inner, outer in ((a, b), (b, a)):
        witness = inner.representative_point()
        if outer.contains(witness) and outer.boundary.distance(witness) > _TOL:
            return True
    left = shapely.get_parts(shapely.constrained_delaunay_triangles(a))
    right = shapely.get_parts(shapely.constrained_delaunay_triangles(b))
    i, j = shapely.STRtree(right).query(left, predicate="dwithin", distance=_TOL)
    if not len(i):
        raise ValueError("Không thể xác nhận độ chồng lấn.")
    va = shapely.get_coordinates(left[i]).reshape(-1, 4, 2)[:, :3]
    vb = shapely.get_coordinates(right[j]).reshape(-1, 4, 2)[:, :3]
    diff = (va[:, :, None] - vb[:, None, :]).reshape(-1, 9, 2)
    obstacle = shapely.union_all(shapely.convex_hull(shapely.multipoints(diff)))
    origin = shapely.Point(0, 0)
    if obstacle.contains(origin) and origin.distance(obstacle.boundary) <= _TOL:
        return False
    # Two near-parallel edges can yield a positive DE-9IM interior test
    # while the Minkowski obstacle rounds *away* from the origin. Never
    # infer validity from tiny intersection area (a sliver can be contained).
    # Require a positive distance after an explicit rigid translation. The
    # clearance must dominate rounding error in the translated coordinates.
    guard = 32 * math.ulp(max(map(abs, (*a.bounds, *b.bounds, 1.))))
    shift = 1e-7
    if guard < shift:
        coords = shapely.get_coordinates(b)
        for v in ((shift, 0), (-shift, 0), (0, shift), (0, -shift)):
            moved = shapely.Polygon(coords + v)
            if moved.is_valid and a.distance(moved) > guard:
                return False
    return True


def _check_overlap(polygons, labels):
    if len(polygons) < 2:
        return
    geoms = np.asarray(polygons, dtype=object)
    tree = shapely.STRtree(geoms)
    # Bound the working set even for malformed layouts with many identical copies.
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


def _invalid(error, elapsed_s):
    return {"valid": False, "errors": [str(error)], "elapsed_s": elapsed_s}


class Checker:
    """Reuse an independently validated pattern catalogue across checkpoints."""

    def __init__(self, inp, *, cache=True):
        self._cache = OrderedDict() if cache else None
        self._lock = Lock()
        try:
            with np.errstate(over="raise", invalid="raise"):
                self._read(inp)
        except _BAD_DATA as exc:
            raise ValueError(str(exc)) from exc

    def _read(self, inp):
        _require(isinstance(inp, dict) and _number(inp.get("W")) and inp["W"] > 0,
                 "Khổ vải W phải là số dương hữu hạn theo mm.")
        self.width = inp["W"]
        self.order = _mix(inp.get("order"), "Đơn hàng")
        pieces = inp.get("pieces")
        _require(isinstance(pieces, list) and pieces, "Thiếu danh sách chi tiết rập.")
        self.patterns = {}
        self.need = {s: {} for s in SIZES}
        for row in pieces:
            _require(isinstance(row, dict), "Chi tiết rập sai cấu trúc.")
            size, pid = _identity(row, "id")
            label = f"Rập {size} · {pid}"
            _require((size, pid) not in self.patterns, f"Trùng {label}.")
            count = row.get("quantity")
            _require(_int(count, 1), f"{label} cần quantity là số nguyên dương.")
            pts = _vertices(row.get("vertices"), label)
            poly = shapely.Polygon(pts)
            _require(poly.is_valid and 0 < poly.area < math.inf, f"{label} không phải đa giác đơn có diện tích dương.")
            offsets = pts - pts[0]
            far = int(np.argmax(np.square(offsets).sum(axis=1)))
            self.patterns[size, pid] = _Pattern(offsets, far, poly.area)
            self.need[size][pid] = count
        self.unit = {}
        for s in SIZES:
            _require(not self.order[s] or self.need[s], f"Thiếu bộ rập cỡ {s}.")
            self.unit[s] = math.fsum(self.patterns[s, k].area * n for k, n in self.need[s].items())
            _require(math.isfinite(self.unit[s]), f"Diện tích rập cỡ {s} quá lớn.")

    def angle_rules(self, angles, rotation):
        """Validate one preset per catalogue entry, shared by all its copies."""
        _require(isinstance(angles, list), "Góc đặt trước phải là danh sách chi tiết.")
        _require(not angles or rotation == "free", "Chỉ được đặt trước góc ở chế độ Tự do.")
        rules = {}
        for row in angles:
            _require(isinstance(row, dict) and row.keys() == {"size", "piece_id", "angle"},
                     "Mỗi góc đặt trước cần đúng ba trường size, piece_id và angle.")
            size, pid = _identity(row, "piece_id")
            label = f"chi tiết {pid} cỡ {size}"
            _require((size, pid) in self.patterns, f"Không có {label} trong danh sách rập.")
            _require((size, pid) not in rules, f"Trùng góc đặt trước cho {label}.")
            angle = row["angle"]
            _require(type(angle) is int and angle in (0, 180),
                     f"Góc đặt trước cho {label} phải là số nguyên 0° hoặc 180°.")
            rules[size, pid] = angle
        return rules

    def piece_angle(self, row):
        """Infer a pose for the editor even if other pieces currently overlap."""
        size, pid = _identity(row, "piece_id")
        pattern = self.patterns[size, pid]
        label = f"Chi tiết {pid} cỡ {size}"
        pts = _vertices(row["vertices"], label, len(pattern.offsets))
        return pattern.angle(pts, label, continuous=True)

    def check(self, result, *, rotation="free", limits=None, mix=None, constraints=None,
              angles=None, elapsed_s=0.0):
        try:
            if not _number(elapsed_s) or elapsed_s < 0:
                return _invalid("Thời gian không hợp lệ.", 0.0)
            with np.errstate(over="raise", invalid="raise"):
                rules = self.angle_rules(angles, rotation) if angles is not None else {}
                return self._check(result, rotation, limits, mix, constraints, rules, elapsed_s)
        except _BAD_DATA as exc:
            return _invalid(exc, elapsed_s if type(elapsed_s) in (int, float) else 0.0)

    def _check(self, result, rotation, limits, mix, constraints, rules, elapsed_s):
        _require(rotation in ("fixed", "set", "free", "any"), "Chế độ chiều hướng không hợp lệ.")
        max_layers, max_sets, table = _limits(limits)
        locks = _locks(constraints, rotation)
        target = self.order if mix is None else _mix(mix, "Phối cỡ")
        _require(isinstance(result, dict) and result.keys() == {"markers", "placements"},
                 "Kết quả chỉ gồm markers và placements.")
        markers, placements = result["markers"], result["placements"]
        _require(isinstance(markers, list) and markers, "Thiếu danh sách sơ đồ.")
        _require(isinstance(placements, list) and placements, "Thiếu danh sách chi tiết đã đặt.")

        spreads = {}
        for marker in markers:
            _require(isinstance(marker, dict) and marker.keys() == {"marker_id", "spreads"},
                     "Mỗi sơ đồ chỉ gồm marker_id và spreads.")
            mid, h = marker["marker_id"], marker["spreads"]
            _require(_int(mid) and mid not in spreads, "Mã sơ đồ phải là số nguyên không âm và không trùng.")
            _require(isinstance(h, list) and h and all(_int(n, 1) for n in h),
                     f"Sơ đồ {mid} cần số lớp nguyên dương cho từng bàn trải.")
            _require(max(h) <= max_layers, f"Sơ đồ {mid} vượt số lớp tối đa trên một bàn trải.")
            _require(mix is None or (len(markers) == 1 and h == [1]),
                     "Giác theo phối cỡ chỉ dùng một sơ đồ một lớp.")
            spreads[mid] = h.copy()

        groups = {mid: {} for mid in spreads}
        records = defaultdict(list)
        for i, row in enumerate(placements):
            _require(isinstance(row, dict) and row.keys() == {
                "marker_id", "set_id", "size", "piece_id", "vertices"
            }, f"Chi tiết thứ {i+1} sai cấu trúc.")
            mid, sid = row["marker_id"], row["set_id"]
            _require(_int(mid) and mid in spreads, f"Chi tiết thứ {i+1} tham chiếu sơ đồ không có.")
            _require(_int(sid), f"Sơ đồ {mid} có mã bộ sai kiểu hoặc âm.")
            size, pid = _identity(row, "piece_id")
            _require((size, pid) in self.patterns, f"Không có rập {size} · {pid}.")
            if sid not in groups[mid]:
                groups[mid][sid] = (size, Counter())
            set_size, counts = groups[mid][sid]
            _require(set_size == size, f"Sơ đồ {mid} · bộ {sid} lẫn cỡ {set_size} và {size}.")
            records[mid].append((i, sid, size, pid, counts[pid], row["vertices"]))
            counts[pid] += 1

        produced = dict.fromkeys(SIZES, 0)
        summaries = []
        for mid, sets in groups.items():
            _require(sets, f"Sơ đồ {mid} trống.")
            _require(len(sets) <= max_sets, f"Sơ đồ {mid} vượt số bộ tối đa.")
            counts = dict.fromkeys(SIZES, 0)
            for sid, (size, actual) in sets.items():
                for pid, quantity in self.need[size].items():
                    if actual[pid] != quantity:
                        diff = quantity - actual[pid]
                        detail = "thiếu" if diff > 0 else "thừa"
                        raise ValueError(f"Sơ đồ {mid} · bộ {sid} cỡ {size} {detail} {abs(diff)} chi tiết {pid}.")
                counts[size] += 1
            layers = sum(spreads[mid])
            for size in SIZES:
                produced[size] += counts[size] * layers
            summaries.append(dict(marker_id=mid, spreads=spreads[mid], layers=layers, mix=counts))
        for size in SIZES:
            _require(produced[size] == target[size],
                     f"Cỡ {size} cần {target[size]} bộ, đang có {produced[size]}.")

        angles = [0] * len(placements)
        used = defaultdict(list)
        for info in summaries:
            mid = info["marker_id"]
            length = self._geometry(mid, records[mid], rotation, angles, locks, rules, table)
            areas = {s: n * self.unit[s] for s, n in info["mix"].items()}
            area = math.fsum(areas.values())
            info.update(length_mm=length, area_mm2=area, utilization_pct=_utilization(area, self.width * length))
            for size, value in areas.items():
                used[size].append(length * info["layers"] * (value / area))
        if locks:
            raise ValueError(f"Không tìm thấy chi tiết đã khóa {next(iter(locks))}.")

        length = math.fsum(m["length_mm"] * m["layers"] for m in summaries)
        area = math.fsum(self.unit[s] * n for s, n in produced.items())
        fabric = self.width * length
        utilization = _utilization(area, fabric)
        waste_m = (fabric - area) / self.width / 1000
        _require(math.isfinite(waste_m), "Lượng vải thừa vượt phạm vi số thực.")
        products = sum(produced.values())
        return dict(valid=True, errors=[], markers=summaries, angles=angles, elapsed_s=elapsed_s,
                    marker_count=len(summaries), spread_count=sum(map(len, spreads.values())),
                    products=products, produced=produced, length_mm=length, area_mm2=area,
                    fabric_mm2=fabric, utilization_pct=utilization,
                    waste_m=waste_m, average_m=length / products / 1000,
                    per_size_m={s: math.fsum(used[s]) / n / 1000 for s, n in produced.items() if n})

    def _positions(self, mid, records, continuous=False):
        # Cache only geometry within this order, never a score. Compare the
        # complete typed bytes, not a digest or mutable list identity. marshal
        # is only used to *write* an in-memory key, no data is deserialized.
        if self._cache is not None:
            key = marshal.dumps((continuous, [(r[2], r[3], r[5]) for r in records]))
            with self._lock:
                if key in self._cache:
                    self._cache.move_to_end(key)
                    return self._cache[key]

        labels, shapes, angles = [], [], []
        for _, sid, size, pid, copy, points in records:
            label = f"Sơ đồ {mid} · bộ {sid} · {size} · {pid} #{copy+1}"
            pattern = self.patterns[size, pid]
            pts = _vertices(points, label, len(pattern.offsets))
            angles.append(pattern.angle(pts, label, continuous))
            labels.append(label)
            shapes.append(pts)
        # Construct all GEOS polygons in one pass, preserving vertex order.
        owner = np.repeat(np.arange(len(shapes)), [len(v) for v in shapes])
        rings = shapely.linearrings(np.concatenate(shapes), indices=owner)
        polygons = shapely.polygons(rings)
        areas = shapely.area(polygons)
        bad = np.flatnonzero(~shapely.is_valid(polygons) | (areas <= 0) | ~np.isfinite(areas))
        if bad.size:
            raise ValueError(f"{labels[bad[0]]} có đường viền không hợp lệ.")
        boxes = shapely.bounds(polygons)
        outside = np.flatnonzero((boxes[:, :2].min(axis=1) < -_TOL) | (boxes[:, 3] > self.width + _TOL))
        if outside.size:
            raise ValueError(f"{labels[outside[0]]} vượt biên vải.")
        _check_overlap(polygons, labels)
        positions = tuple(zip(angles, boxes[:, 0].tolist(), boxes[:, 1].tolist(), boxes[:, 2].tolist()))
        if self._cache is not None and len(key) <= (1 << 20):
            with self._lock:
                self._cache[key] = positions
                if len(self._cache) > 32:
                    self._cache.popitem(last=False)
        return positions

    def _geometry(self, mid, records, rotation, angles, locks, rules, table):
        # Check every mutable setting and set assignment on every invocation.
        length, by_set = 0, {}
        positions = self._positions(mid, records, rotation == "any")
        for (i, sid, size, pid, copy, points), (angle, x, y, right) in zip(records, positions):
            label = f"Sơ đồ {mid} · bộ {sid} · {size} · {pid} #{copy+1}"
            if rotation == "fixed" and angle:
                raise ValueError(f"{label} phải giữ nguyên hướng 0°.")
            if rotation == "set" and by_set.setdefault(sid, angle) != angle:
                raise ValueError(f"{label} khác hướng với các chi tiết cùng bộ.")
            preset = rules.get((size, pid))
            if preset is not None and angle != preset:
                raise ValueError(f"{label} đang ở góc {angle}°, khác góc đặt trước {preset}°.")
            angles[i] = angle
            _require(right <= table + _TOL, f"{label} vượt chiều dài bàn cắt.")
            length = max(length, right)
            if lock := locks.pop((mid, sid, size, pid, copy), None):
                _require(angle == lock["angle"] or rotation == "any" and
                         self._matches_angle(size, pid, points, lock["angle"]), f"{label} sai góc đã khóa.")
                if "x" in lock:
                    _require(math.hypot(x - lock["x"], y - lock["y"]) <= _TOL, f"{label} lệch vị trí đã khóa.")
        return length

    def _matches_angle(self, size, pid, points, angle):
        rel = np.asarray(points, dtype=np.float64) - points[0]
        return self.patterns[size, pid].rotation_error(rel, math.radians(angle)) <= _TOL


def validate_input(inp):
    """Raise ValueError for an invalid order or pattern catalogue."""
    Checker(inp)


def check(inp, result, *, rotation="free", limits=None, mix=None, constraints=None,
          angles=None, elapsed_s=0.0):
    """Check an order, or one marker with exactly the specified mix and one layer."""
    try:
        checker = Checker(inp, cache=False)
    except ValueError as exc:
        return _invalid(exc, elapsed_s if _number(elapsed_s) and elapsed_s >= 0 else 0.0)
    return checker.check(result, rotation=rotation, limits=limits, mix=mix,
                         constraints=constraints, angles=angles, elapsed_s=elapsed_s)


def aggregate(scores):
    """Pool by area over valid orders. Elapsed time includes unsuccessful attempts."""
    scores = list(scores)
    valid = [s for s in scores if s.get("valid") is True]
    area = math.fsum(s["area_mm2"] for s in valid)
    fabric = math.fsum(s["fabric_mm2"] for s in valid)
    return dict(valid_count=len(valid), invalid_count=len(scores) - len(valid),
                area_mm2=area, fabric_mm2=fabric, length_mm=math.fsum(s["length_mm"] for s in valid),
                utilization_pct=_utilization(area, fabric) if fabric else None,
                elapsed_s=math.fsum(s.get("elapsed_s", 0.0) for s in scores))


# Candidate evaluation only. Keep the reference geometry pass above independent
# so final checks and concurrent audits never use the early clearance shortcut.
# Geometry cache and clearance certificate adapted from 3C (d1fe6d6).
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


def _fast_too_deep(a, b):
    # Preserve the reference's axis and containment decisions before trying
    # clearance. Tiny area alone cannot rule out a contained thin piece.
    ax, ay, bx, by = a.bounds
    cx, cy, dx, dy = b.bounds
    if min(bx-cx, dx-ax, by-cy, dy-ay) <= _TOL:
        return False
    for inner, outer in ((a, b), (b, a)):
        witness = inner.representative_point()
        if outer.contains(witness) and outer.boundary.distance(witness) > _TOL:
            return True
    try:
        if _shift_separates(a, b):
            return False
    except (GEOSException, ValueError, ArithmeticError):
        pass
    # Inconclusive or failed clearance must still undergo the original test.
    return _too_deep(a, b)


def _fast_check_overlap(polygons, labels):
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
            if _fast_too_deep(geoms[u], geoms[v]):
                raise ValueError(f"{labels[u]} chồng lên {labels[v]} quá 0,01 mm.")


class FastChecker(Checker):
    """Evaluate candidates for one order. Use Checker for the final result."""

    def __init__(self, inp):
        super().__init__(inp)
        self._cache_bytes = 0

    def _positions(self, mid, records, continuous=False):
        # Full typed keys, never digests. The caller rechecks set membership,
        # rotation, locks and table limits even on a geometry hit.
        key = marshal.dumps((continuous, [(r[2], r[3], r[5]) for r in records]))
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
            pts = _vertices(points, label, len(pattern.offsets))
            angles.append(pattern.angle(pts, label, continuous))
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
        outside = np.flatnonzero((boxes[:, :2].min(axis=1) < -_TOL)
                                 | (boxes[:, 3] > self.width + _TOL))
        if outside.size:
            raise ValueError(f"{labels[outside[0]]} vượt biên vải.")
        _fast_check_overlap(polygons, labels)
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


def main():
    parser = argparse.ArgumentParser(prog="./script/run.sh check", description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("result", type=Path)
    parser.add_argument("--rotation", choices=["fixed", "set", "free", "any"], default="free")
    parser.add_argument("--max-layers", type=int)
    parser.add_argument("--max-sets", type=int)
    parser.add_argument("--max-length-mm", type=float)
    parser.add_argument("--mix", help='Single marker, e.g. \'{"M": 2, "XL": 1}\'')
    parser.add_argument("--constraints", type=Path, help="JSON list of locks")
    parser.add_argument("--angles", type=Path, help="JSON list of per-size piece angle presets (free only)")
    parser.add_argument("--elapsed-s", type=float, default=0.0)
    args = parser.parse_args()

    def unique(pairs):
        data = dict(pairs)
        _require(len(data) == len(pairs), "Có tên trường JSON bị trùng.")
        return data

    def read(path):
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)

    limits = {k: getattr(args, k) for k in ("max_layers", "max_sets", "max_length_mm")}
    try:
        angles = read(args.angles) if args.angles else []
        _require(isinstance(angles, list), "Góc đặt trước phải là danh sách chi tiết.")
        score = check(read(args.input), read(args.result), rotation=args.rotation,
                      limits=limits, mix=json.loads(args.mix, object_pairs_hook=unique) if args.mix else None,
                      constraints=read(args.constraints) if args.constraints else None,
                      angles=angles, elapsed_s=args.elapsed_s)
    except (OSError, ValueError, RecursionError) as exc:
        score = _invalid(exc, 0.0)
    print(json.dumps(score, indent=2, ensure_ascii=False, allow_nan=False))
    return 0 if score["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
