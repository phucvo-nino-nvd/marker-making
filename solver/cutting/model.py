"""Shared representation for the planner and geometry backends, in millimetres.

A pose is (minimum x, minimum y, degrees). The reference vertex and winding of
the supplied outline never change. Positions are for physical copies, layers
live only on the cutting plan.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from typing import NamedTuple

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
    """Triangulate about the first point to avoid distant drawing origins."""
    u, v = points[0]
    return abs(math.fsum((x-u)*(b-v) - (a-u)*(y-v)
                         for (x, y), (a, b) in zip(points[1:], points[2:]))) / 2


@dataclass(frozen=True, slots=True)
class Shape:
    size: str
    pid: str | int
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
            raise ValueError("Góc giác khác 0° và 180°.")
        return [[x+u, y+v] for u, v in self.points]

    def turned(self, angle):
        """Rotate counterclockwise, then anchor the new bounding box at (0, 0)."""
        if angle == 0:
            return self
        radians = math.radians(angle)
        c, s = math.cos(radians), math.sin(radians)
        if angle in (90, 180, 270):
            c, s = round(c), round(s)
        return Shape.read(dict(size=self.size, id=self.pid, quantity=self.quantity,
                               vertices=[(c*x - s*y, s*x + c*y) for x, y in self.points]))

    def fitting_angle(self, width, length):
        """Shortest turn that fits the table, for a piece too tall at 0° and 180°."""
        def fit(angle):
            p = self.turned(angle)
            return (p.height > width + 1e-8 or p.width > length + 1e-8, p.width, angle)
        # Hull edges parallel to either axis give the extreme bounding boxes.
        hull = list(Polygon(self.points).convex_hull.exterior.coords)
        angles = {0., 90.}
        for (x, y), (u, v) in zip(hull, hull[1:]):
            angle = -math.degrees(math.atan2(v-y, u-x))
            angles.update((angle % 180, (angle+90) % 180))
        best = min(map(fit, angles))
        if best[0]:
            best = min(map(fit, range(180)))
        if best[0]:
            raise ValueError(f"Chi tiết {self.pid} cỡ {self.size} vượt khổ vải hoặc chiều dài bàn cắt ở mọi góc.")
        return best[2]


class Item(NamedTuple):
    shape: int
    set_id: int
    copy: int
    angle: int = -1
    lock: Pose | None = None


def from_placement(shape, pl):
    pts = pl["vertices"]
    if not isinstance(pts, list) or len(pts) != len(shape.points):
        raise ValueError("Sai số đỉnh khi chỉnh sơ đồ.")
    if any(not isinstance(p, list) or len(p) != 2 or
           any(type(a) not in (float, int) or not math.isfinite(a) for a in p)
           for p in pts):
        raise ValueError("Tọa độ không hợp lệ.")
    xs, ys = zip(*pts)
    x, y = min(xs), min(ys)
    for angle in (0, 180):
        pose = (x, y, angle)
        if all(math.dist(a, b) <= 0.01000001 for a, b in zip(pts, shape.vertices(pose))):
            return pose
    raise ValueError("Hình dạng, thứ tự đỉnh hoặc góc xoay đã thay đổi.")


class Order:
    def __init__(self, inp, rotation, limits, angles=None, turn=False):
        self.inp = inp
        self.width = inp["W"]
        self.demand = parse_mix(inp["order"])
        self.rotation = rotation
        self.limits = limits
        self.max_length = limits.get("max_length_mm", math.inf)
        self.max_sets = limits.get("max_sets", math.inf)
        self.shapes = tuple(Shape.read(p) for p in inp["pieces"])
        # Any-angle jobs reuse the half-turn search. A piece that only fits the
        # table after turning enters it as a pre-turned outline.
        self.turn = turn
        self.source = self.shapes
        if turn:
            self.shapes = tuple(
                p.turned(p.fitting_angle(self.width, self.max_length))
                if self.demand[SIZES.index(p.size)] and (
                    p.height > self.width + 1e-8 or p.width > self.max_length + 1e-8) else p
                for p in self.shapes)
        self.angles = tuple(0 if rotation == "fixed" else (angles or {}).get((p.size, p.pid), -1)
                            for p in self.shapes)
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
                if p.height > self.width + 1e-8 or p.width > self.max_length + 1e-8:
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

    def turned_piece(self, i, row, rule, angle_of):
        """Add the outline at its present angle, so that angle is 0° to the search."""
        current, angle = angle_of(row), rule.get("angle")
        if self.shapes[i] is self.source[i] and current in (0, 180) and angle in (None, 0, 180):
            return i, from_placement(self.shapes[i], row), rule
        vertices = [tuple(p) for p in row["vertices"]]
        shape = Shape.read(dict(size=row["size"], id=row["piece_id"],
                                quantity=self.shapes[i].quantity, vertices=vertices))
        if angle is not None and abs((angle - current + 180) % 360 - 180) > 1e-9:
            shape = self.source[i].turned(angle)
        self.shapes += (shape,)
        pose = min(x for x, _ in vertices), min(y for _, y in vertices), 0
        return len(self.shapes) - 1, pose, dict(rule, angle=0) if rule else rule

    def edit(self, initial, target, constraints, angle_of=None):
        """Keep the set and occurrence identifiers even for duplicate shapes."""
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
            if self.turn and not (type(angle) in (int, float) and 0 <= angle < 360):
                raise ValueError("Góc khóa phải từ 0° đến dưới 360°.")
            if key in locked or not (self.turn or angle in (0, 180)):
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
            shape = i
            if self.turn:
                shape, pose, rule = self.turned_piece(i, row, rule, angle_of)
            else:
                pose = from_placement(self.shapes[i], row)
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
            items.append(Item(shape, sid, pos, angle, lock))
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
