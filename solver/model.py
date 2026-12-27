from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import NamedTuple

from shapely import STRtree
from shapely.geometry import Polygon

SIZES = ("S", "M", "L", "XL")
Mix = tuple[int, int, int, int]
Pose = tuple[float, float, float]
KEYS = ("max_layers", "max_sets", "max_length_mm")


def parse_mix(value: dict) -> Mix:
    if not isinstance(value, dict) or value.keys() - set(SIZES):
        raise ValueError("Phối cỡ phải gồm số bộ của các cỡ S, M, L, XL.")
    mix = tuple(value.get(s, 0) for s in SIZES)
    if any(type(n) is not int or n < 0 for n in mix) or not any(mix):
        raise ValueError("Nhập số bộ nguyên không âm và chọn ít nhất một bộ.")
    return mix


def by_size(mix: Mix) -> dict:
    return dict(zip(SIZES, mix))


def positive(value, field, integer=False):
    if type(value) not in (int, float) or (integer and type(value) is not int) or not (
        0 < value < math.inf
    ):
        raise ValueError(f"{field} phải là số {'nguyên ' if integer else ''}dương.")
    return value


def parse_limits(raw) -> dict:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or raw.keys() - set(KEYS):
        raise ValueError("Giới hạn bàn trải, tổng bộ hoặc chiều dài bàn cắt không đúng.")
    labels = ("Số lớp", "Số bộ", "Chiều dài bàn cắt")
    return {k: positive(raw[k], label, k != KEYS[-1])
            for k, label in zip(KEYS, labels) if raw.get(k) is not None}


def area(points):
    u, v = points[0]
    return abs(math.fsum((x-u)*(b-v) - (a-u)*(y-v)
                         for (x, y), (a, b) in zip(points[1:], points[2:]))) / 2


@dataclass(frozen=True, slots=True)
class Shape:
    size: str
    pid: str | int | float
    quantity: int
    area: float
    width: float
    height: float
    points: tuple

    @classmethod
    def read(cls, p):
        xs, ys = zip(*p["vertices"])
        left, bottom = min(xs), min(ys)
        pts = tuple((x - left, y - bottom) for x, y in p["vertices"])
        return cls(p["size"], p["id"], p["quantity"], area(pts), max(xs) - left,
                   max(ys) - bottom, pts)

    def vertices(self, pose):
        x, y, angle = pose
        if angle == 180:
            return [[x + (self.width-u), y + (self.height-v)] for u, v in self.points]
        if angle != 0:
            return self.turned(angle).vertices((x, y, 0))
        return [[x+u, y+v] for u, v in self.points]

    def turned(self, angle):
        """Rotate first, then anchor the new bounding box at (0, 0)."""
        if angle == 0:
            return self
        radians = math.radians(angle)
        c, s = math.cos(radians), math.sin(radians)
        if angle in (90, 180, 270):
            c, s = round(c), round(s)
        pts = [(c*x - s*y, s*x + c*y) for x, y in self.points]
        xs, ys = zip(*pts)
        left, bottom = min(xs), min(ys)
        return Shape(self.size, self.pid, self.quantity, self.area, max(xs)-left, max(ys)-bottom,
                     tuple((x-left, y-bottom) for x, y in pts))

    def short_angle(self, width, length):
        """Try aligning hull edges with the fabric, including pieces too tall at 0°."""
        hull = list(Polygon(self.points).convex_hull.exterior.coords)
        angles = {0., 90.}
        for (x, y), (u, v) in zip(hull, hull[1:]):
            angle = -math.degrees(math.atan2(v-y, u-x))
            angles.update((angle % 180, (angle+90) % 180))

        def best(options):
            return min(((shape.width, shape.height, a) for a in options if
                        (shape := self.turned(a)).height <= width + 1e-8 and
                        shape.width <= length + 1e-8), default=None)

        fit = best(angles) or best(range(180))
        if fit is None:
            raise ValueError(f"Chưa tìm thấy góc phù hợp cho chi tiết {self.pid} cỡ {self.size}.")
        return fit[2]


class Item(NamedTuple):
    shape: int
    set_id: int
    copy: int
    angle: float = -1
    lock: Pose | None = None


def from_placement(shape, pl, angle_of=None):
    pts = pl["vertices"]
    if not isinstance(pts, list) or len(pts) != len(shape.points):
        raise ValueError("Sai số đỉnh khi chỉnh sơ đồ.")
    if any(not isinstance(p, list) or len(p) != 2 or
           any(type(a) not in (float, int) or not math.isfinite(a) for a in p)
           for p in pts):
        raise ValueError("Tọa độ không hợp lệ.")
    xs, ys = zip(*pts)
    x, y = min(xs), min(ys)
    if angle_of is not None:
        return x, y, angle_of(pl)
    for angle in (0, 180):
        pose = (x, y, angle)
        if all(math.dist(a, b) <= 0.01000001 for a, b in zip(pts, shape.vertices(pose))):
            return pose
    raise ValueError("Hình dạng, thứ tự đỉnh hoặc góc xoay đã thay đổi.")


class Order:
    def __init__(self, inp, rotation, limits, angles=None):
        self.inp = inp
        self.width = inp["W"]
        self.demand = parse_mix(inp["order"])
        self.rotation = rotation
        self.limits = limits
        self.max_length = limits.get("max_length_mm", math.inf)
        self.max_sets = limits.get("max_sets", math.inf)
        self.shapes = tuple(Shape.read(p) for p in inp["pieces"])
        if rotation == "any" and angles:
            # Native planners see the preset as the new zero. The independent
            # checker keeps the original catalogue and the requested angles.
            self.shapes = tuple(p.turned(angles.get((p.size, p.pid), 0)) for p in self.shapes)
            self.inp = dict(inp, pieces=[
                dict(raw, vertices=p.points) if (p.size, p.pid) in angles else raw
                for raw, p in zip(inp["pieces"], self.shapes)
            ])
            angles = dict.fromkeys(angles, 0)
        self.angles = tuple(0 if rotation == "fixed" else (angles or {}).get((p.size, p.pid), -1)
                            for p in self.shapes)
        self.angle_locks = [dict(size=s, piece_id=pid, angle=angle)
                            for (s, pid), angle in (angles or {}).items()]
        self.lookup = {(p.size, p.pid): i for i, p in enumerate(self.shapes)}
        self.by_size = tuple([i for i, p in enumerate(self.shapes) if p.size == s] for s in SIZES)
        self.areas = tuple(math.fsum(self.shapes[i].area * self.shapes[i].quantity
                                     for i in ids) for ids in self.by_size)
        self.counts = tuple(sum(self.shapes[i].quantity for i in ids) for ids in self.by_size)

    def ideal(self, mix):
        return math.fsum(a*n for a, n in zip(self.areas, mix)) / self.width

    def fits_bounds(self, mix):
        return (0 < sum(mix) <= self.max_sets and self.ideal(mix) <= self.max_length + 1e-7
                and all(self.areas[k] > 0 for k, n in enumerate(mix) if n))

    def validate_mix(self, mix):
        if sum(mix) > self.max_sets:
            raise ValueError("Phối cỡ vượt số bộ tối đa trên một sơ đồ.")
        for k, n in enumerate(mix):
            if not n:
                continue
            if not self.by_size[k]:
                raise ValueError(f"Không có rập cho cỡ {SIZES[k]}.")
            for i in self.by_size[k]:
                p = self.shapes[i]
                if self.rotation != "any" and (p.height > self.width + 1e-8 or p.width > self.max_length + 1e-8):
                    raise ValueError(f"Chi tiết {p.pid} cỡ {p.size} vượt khổ vải hoặc chiều dài bàn cắt.")
        if self.ideal(mix) > self.max_length + 1e-7:
            raise ValueError("Tổng diện tích chi tiết vượt diện tích bàn cắt.")

    def items(self, mix):
        items = []
        sid = 0
        for k, n in enumerate(mix):
            for _ in range(n):
                sid += 1
                for i in self.by_size[k]:
                    for copy in range(self.shapes[i].quantity):
                        items.append(Item(i, sid, copy, self.angles[i]))
        return tuple(items)

    def placements(self, marker_id, items, poses):
        if len(poses) != len(items):
            raise ValueError("Thiếu vị trí chi tiết khi ghi sơ đồ.")
        rows = []
        for item, pose in zip(items, poses):
            p = self.shapes[item.shape]
            rows.append(dict(marker_id=marker_id, set_id=item.set_id,
                             size=p.size, piece_id=p.pid, vertices=p.vertices(pose)))
        return rows

    def edit(self, initial, target, constraints, angle_of=None):
        if not isinstance(initial, dict) or not isinstance(initial.get("placements"), list):
            raise ValueError("Cần sơ đồ gốc để giác lại.")
        locked = {}
        for rule in constraints:
            if not isinstance(rule, dict):
                raise ValueError("Khóa chi tiết không hợp lệ.")
            if rule.get("marker_id") != target:
                continue
            key = (rule["set_id"], rule["size"], rule["piece_id"], rule["copy"])
            angle = rule.get("angle")
            if self.rotation == "any" and not (type(angle) in (int, float) and 0 <= angle < 360):
                raise ValueError("Góc khóa phải từ 0° đến dưới 360°.")
            if key in locked or (self.rotation != "any" and angle not in (0, 180)):
                raise ValueError("Khóa chi tiết trùng hoặc sai góc.")
            if self.rotation == "fixed" and rule["angle"] != 0:
                raise ValueError("Chế độ một chiều chỉ cho phép góc 0°.")
            locked[key] = rule
        seen = Counter()
        items, poses = [], []
        sizes, directions = {}, {}
        for row in initial["placements"]:
            if row["marker_id"] != target:
                continue
            sid, s, pid = row["set_id"], row["size"], row["piece_id"]
            i = self.lookup.get((s, pid))
            if i is None or sizes.setdefault(sid, s) != s:
                raise ValueError("Sai cỡ hoặc mã chi tiết khi giác lại.")
            pos = seen[sid, i]
            seen[sid, i] += 1
            rule = locked.pop((sid, s, pid, pos), {})
            pose = from_placement(self.shapes[i], row, angle_of)
            angle = rule.get("angle", self.angles[i])
            if self.angles[i] != -1 and angle != self.angles[i]:
                raise ValueError(f"Góc khóa của chi tiết {pid} cỡ {s} khác góc đã chọn.")
            if self.rotation == "set" and angle != -1 and directions.setdefault(sid, angle) != angle:
                raise ValueError("Góc khóa trong cùng bộ không đồng nhất.")
            lock = None
            if "x" in rule or "y" in rule:
                x, y = rule.get("x"), rule.get("y")
                if not all(type(v) in (int, float) and math.isfinite(v) for v in (x, y)):
                    raise ValueError("Khóa vị trí cần đủ hai tọa độ hữu hạn.")
                lock = (x, y, angle)
            items.append(Item(i, sid, pos, angle, lock))
            poses.append(pose)
        if locked or not items:
            raise ValueError("Không tìm thấy sơ đồ hoặc chi tiết cần khóa.")
        for sid, s in sizes.items():
            for i in self.by_size[SIZES.index(s)]:
                p = self.shapes[i]
                if seen[sid, i] != p.quantity:
                    raise ValueError(f"Bộ {sid} cỡ {s} cần đúng {p.quantity} chi tiết {p.pid}.")
        if self.rotation == "set":
            items = [it._replace(angle=directions.get(it.set_id, -1)) for it in items]
        mix = tuple(list(sizes.values()).count(s) for s in SIZES)
        self.validate_mix(mix)
        return mix, tuple(items), poses


COORD_TOL = 0.005
OVERLAP_DEPTH = 0.005


def penetration(a, b):
    if a.intersection(b).area <= 1e-4:
        return 0.0
    return OVERLAP_DEPTH * 2 if a.buffer(-OVERLAP_DEPTH).intersects(b) else OVERLAP_DEPTH


def validate_file(data_path, result_path, **limits):
    with open(data_path, encoding="utf-8") as f, open(result_path, encoding="utf-8") as g:
        return validate(json.load(f), json.load(g), **limits)


def validate(data, result, mode="free_180", max_plies=None, max_sets=None, max_length=None,
             order=None, angle_locks=(), locked=()):


    err, W = [], data["W"]
    tpl = {(p["size"], p["id"]): p for p in data["pieces"]}
    spreads = {m["marker_id"]: m["spreads"] for m in result["markers"]}
    if len(spreads) != len(result["markers"]):
        err.append("duplicate marker_id")
    by_marker = defaultdict(list)
    for p in result["placements"]:
        by_marker[p["marker_id"]].append(p)
    if set(by_marker) != set(spreads):
        err.append("markers and placements do not match")

    cut, stats = Counter(), {"markers": {}, "min_gap": math.inf, "min_edge": math.inf}
    for mid, pls in by_marker.items():
        plies = spreads.get(mid, [])
        if any((not isinstance(s, int)) or s <= 0 for s in plies):
            err.append(f"marker {mid}: bad spreads {plies}")
        if max_plies and max(plies) > max_plies:
            err.append(f"marker {mid}: spread exceeds {max_plies} plies")
        sets, set_size, set_rot, polys = defaultdict(Counter), {}, defaultdict(set), []
        for p in pls:
            key = (p["size"], p["piece_id"])
            if key not in tpl:
                err.append(f"marker {mid}: unknown piece {key}")
                continue
            src, dst = tpl[key]["vertices"], p["vertices"]
            sid = p["set_id"]
            if set_size.setdefault(sid, p["size"]) != p["size"]:
                err.append(f"marker {mid} set {sid}: mixed sizes")
            sets[sid][p["piece_id"]] += 1
            if len(src) != len(dst):
                err.append(f"marker {mid} {key}: vertex count changed")
                continue
            rots = set()
            for rot, s in ((0, 1), (180, -1)):
                tx, ty = dst[0][0] - s * src[0][0], dst[0][1] - s * src[0][1]
                if all(abs(tx + s * a[0] - b[0]) < COORD_TOL and abs(ty + s * a[1] - b[1]) < COORD_TOL
                       for a, b in zip(src, dst)):
                    rots.add(rot)
            if not rots:
                err.append(f"marker {mid} set {sid} {key}: not a 0/180 rigid move")
            if mode == "all_one_way" and 0 not in rots:
                err.append(f"marker {mid} set {sid} {key}: rotated in all_one_way")
            for a in angle_locks:
                if a["piece_id"] == p["piece_id"] and a.get("size", p["size"]) == p["size"] and a.get("set_id", sid) == sid and a["angle"] not in rots:
                    err.append(f"marker {mid} set {sid} {key}: angle lock {a['angle']} not respected")
            if len(rots) == 1:
                set_rot[sid] |= rots
            xs, ys = [v[0] for v in dst], [v[1] for v in dst]
            if min(xs) < -COORD_TOL or min(ys) < -COORD_TOL or max(ys) > W + COORD_TOL:
                err.append(f"marker {mid} set {sid} {key}: outside fabric")
            stats["min_edge"] = min(stats["min_edge"], min(xs), min(ys), W - max(ys))
            poly = Polygon(dst)
            if not poly.is_valid:
                poly = poly.buffer(0)
            polys.append(poly)
        for sid, cnt in sets.items():
            need = {p["id"]: p["quantity"] for p in data["pieces"] if p["size"] == set_size[sid]}
            if dict(cnt) != need:
                err.append(f"marker {mid} set {sid}: incomplete or excess pieces")
            if mode == "per_set_one_way" and len(set_rot[sid]) > 1:
                err.append(f"marker {mid} set {sid}: mixed directions")
            cut[set_size[sid]] += sum(plies)
        if max_sets and len(sets) > max_sets:
            err.append(f"marker {mid}: more than {max_sets} sets")

        tree = STRtree(polys)
        ia, ib = tree.query(polys, predicate="dwithin", distance=2.0)
        for i, j in zip(ia.tolist(), ib.tolist()):
            if i >= j:
                continue
            if penetration(polys[i], polys[j]) > OVERLAP_DEPTH:
                err.append(f"marker {mid}: overlap between placements {i} and {j}")
            stats["min_gap"] = min(stats["min_gap"], polys[i].distance(polys[j]))
        length = max(v[0] for p in pls for v in p["vertices"])
        if max_length and length > max_length + COORD_TOL:
            err.append(f"marker {mid}: length {length:.2f} exceeds table")
        area = sum(p.area for p in polys)
        stats["markers"][mid] = {"length": length, "area": area, "plies": sum(plies), "sets": len(sets),
                                 "util": area / (length * W) * 100}
    have = defaultdict(list)
    for p in result["placements"] if locked else ():
        have[p["marker_id"], p["set_id"], p["size"], p["piece_id"]].append(p["vertices"])
    for l in locked:
        near = [v for v in have[l["marker_id"], l["set_id"], l["size"], l["piece_id"]]
                if len(v) == len(l["vertices"]) and all(math.dist(a, b) < 1e-6 for a, b in zip(v, l["vertices"]))]
        if not near:
            err.append(f"locked piece moved: marker {l['marker_id']} set {l['set_id']} {l['size']}/{l['piece_id']}")
    order = {k: v for k, v in (order or data["order"]).items() if v}
    if dict(cut) != order:
        err.append(f"order mismatch: cut {dict(cut)} order {order}")
    fabric = sum(m["length"] * m["plies"] for m in stats["markers"].values())
    area = sum(m["area"] * m["plies"] for m in stats["markers"].values())
    stats["fabric_m"], stats["ideal_m"] = fabric / 1000, area / W / 1000
    stats["util"] = area / (fabric * W) * 100 if fabric else 0
    return err, stats
