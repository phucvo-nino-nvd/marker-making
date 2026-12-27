from __future__ import annotations

import math
import os
import random
import time
from collections import Counter
from functools import cache
from itertools import combinations
from typing import Callable

from final_checker import Checker

from . import master, native, planner, turn
from .model import KEYS, SIZES, Order, by_size, parse_limits, parse_mix, positive

MODES = {"free": "free_180", "set": "per_set_one_way", "fixed": "all_one_way",
         "any": "free_180"}  # Initial search and the discrete repacking core.


def validate_request(req):
    if not isinstance(req, dict):
        raise ValueError("Yêu cầu phải là một đối tượng JSON.")
    if req.get("task", "order") not in ("marker", "order"):
        raise ValueError("Chọn một sơ đồ hoặc lập kế hoạch cắt.")
    if req.get("rotation", "free") not in ("free", "fixed", "set", "any"):
        raise ValueError("Chế độ chiều hướng không hợp lệ.")
    if req.get("device", "cpu") != "cpu":
        raise ValueError("Bộ giải chung kết sử dụng CPU.")
    if type(req.get("seed", 1)) is not int or not 0 <= req.get("seed", 1) < 2**63:
        raise ValueError("Seed phải là số nguyên từ 0 đến 2⁶³−1.")
    if not isinstance(req.get("large_sets", False), bool):
        raise ValueError("large_sets phải là giá trị boolean.")
    if not isinstance(req.get("constraints", []), list):
        raise ValueError("Khóa chi tiết phải là một danh sách.")
    if req.get("initial") is None and (req.get("constraints") or req.get("target_marker") is not None):
        raise ValueError("Cần sơ đồ ban đầu để sử dụng khóa.")
    if req.get("initial") is not None and (type(req.get("target_marker")) is not int or req["target_marker"] < 0):
        raise ValueError("Chọn sơ đồ cần giác lại.")
    if positive(req.get("seconds", 15), "Thời gian") > 600:
        raise ValueError("Thời gian giải tối đa là 600 giây cho mỗi đơn.")
    limits = parse_limits(req.get("limits"))
    checker = Checker(req.get("input"))
    rotation = req.get("rotation", "free")
    if rotation == "any":
        for rule in req.get("constraints", []):
            angle = rule.get("angle") if isinstance(rule, dict) else None
            if type(angle) not in (int, float) or not 0 <= angle < 360:
                raise ValueError("Góc khóa phải từ 0° đến dưới 360°.")
    angles = checker.angle_rules(req["angles"], rotation) if "angles" in req else {}
    if rotation == "any" and angles and req.get("initial") is not None:
        raise ValueError("Khi giác lại ở chế độ Xoay mọi góc, hãy dùng khóa chi tiết thay cho góc đặt trước.")
    order = Order(req["input"], rotation, limits, angles)
    mix = None
    if req.get("task") == "marker" and req.get("mix") is not None:
        mix = parse_mix(req["mix"])
        order.validate_mix(mix)
    return checker, order, mix


def unit_mixes(demand):
    return [tuple(int(i == j) for i in range(4)) for j, n in enumerate(demand) if n]


def preview_mixes(order):
    """Try small exact decompositions without waiting for CP-SAT."""
    units = unit_mixes(order.demand)
    singles = [(m, order.demand[m.index(1)]) for m in units]
    yield singles
    for n in (2, 3):
        if n > order.max_sets:
            break
        plan = []
        for unit, count in singles:
            group = tuple(n * x for x in unit)
            if count >= n and order.fits_bounds(group):
                plan.append((group, count // n))
                count %= n
            if count:
                plan.append((unit, count))
        if plan != singles:
            yield plan
    for k in range(len(units), 1, -1):
        for group in combinations(singles, k):
            mix = tuple(map(sum, zip(*(unit for unit, _ in group))))
            if order.fits_bounds(mix):
                common = min(n for _, n in group)
                rest = [(unit, n - common if (unit, n) in group else n) for unit, n in singles]
                yield [(mix, common)] + [(unit, n) for unit, n in rest if n]


def layout_key(result, score):
    # Ignore marker numbering, order of spreads and permutations of identical
    # copies. The first vertex and the checked angle define the rigid move.
    rows = {m["marker_id"]: [] for m in result["markers"]}
    for p, angle in zip(result["placements"], score["angles"]):
        x, y = p["vertices"][0]
        rows[p["marker_id"]].append((p["size"], repr(p["piece_id"]), angle, round(x, 3), round(y, 3)))
    return sorted((sorted(m["spreads"]), sorted(rows[m["marker_id"]])) for m in result["markers"])


def pack(order, items, variant=0, seed=223):
    shapes, W = order.shapes, order.width
    rng = random.Random(seed)
    poses = [it.lock for it in items]
    ids = [i for i, it in enumerate(items) if it.lock is None]
    a = [shapes[it.shape] if it.angle in (-1, 0, 180) else shapes[it.shape].turned(it.angle)
         for it in items]
    # When copies exactly tile the width, try reserving a continuous offcut.
    if variant == 6 and len(ids) == len(items):
        W = max(p.height for p in a)
    heights = [(0., W, 0.)]

    def occupy(low, high, end):
        nonlocal heights
        new = []
        for lo, hi, x in heights:
            if hi <= low or lo >= high or x >= end:
                new.append((lo, hi, x))
                continue
            if lo < low:
                new.append((lo, low, x))
            if new and new[-1][2] == end and abs(new[-1][1] - max(low, lo)) < 1e-10:
                new[-1] = new[-1][0], min(hi, high), end
            else:
                new.append((max(lo, low), min(hi, high), end))
            if hi > high:
                new.append((high, hi, x))
        heights = new

    for i, pose in enumerate(poses):
        if pose:
            x, y, _ = pose
            occupy(y, y+a[i].height, x+a[i].width)
    if variant == 0:
        ids.sort(key=lambda i: (-a[i].width, -a[i].height))
    elif variant == 1:
        ids.sort(key=lambda i: (-a[i].height*a[i].width, -a[i].width))
    elif variant == 2:
        ids.sort(key=lambda i: (-a[i].height, -a[i].width))
    elif variant == 5:
        ids.sort(key=lambda i: (a[i].width, a[i].height))
    else:
        ids.sort(key=lambda i: -a[i].area*rng.uniform(0.4, 1.6))
    orientation = {}
    for i in ids:
        p, it = a[i], items[i]
        best = None
        for j, (y, _, x) in enumerate(heights):
            if y + p.height > W + 1e-8:
                break
            cost = 0.
            for k in range(j, len(heights)):
                lo, hi, right = heights[k]
                if lo >= y + p.height - 1e-10:
                    break
                x = max(x, right)
                cost += (min(y+p.height, hi) - lo)*right
            value = (x - 0.12*cost/p.height, x, y)
            if best is None or value < best:
                best = value
        if best is None:
            raise ValueError("Có chi tiết vượt khổ vải.")
        _, x, y = best
        angle = it.angle
        if angle == -1:
            if order.rotation == "set":
                angle = orientation.setdefault(it.set_id, 180*((it.set_id+variant+1) % 2))
            else:
                angle = 180*((i+variant) % 2)
        poses[i] = (x, y, angle)
        occupy(y, y+p.height, x+p.width)
    return poses


class Session:
    def __init__(self, req, publish: Callable | None = None, stop: Callable | None = None,
                 start=None):
        self.start = time.monotonic() if start is None else start
        self.checker, self.order, self.mix = validate_request(req)
        self.req = req
        self.duration = req.get("seconds", 15)
        self.deadline = self.start + self.duration
        self.single = req.get("task") == "marker"
        self.seed = req.get("seed", 1)
        self.row_search = None
        self.alerts = []
        self.continuous = self.order.rotation == "any"
        self.turns = {}
        self.can_turn = self.continuous and turn.binary().is_file()
        if self.continuous and not self.can_turn:
            if self.order.angle_locks:
                self.alerts.append("Đã giữ góc đặt trước. Các chi tiết còn lại chỉ được xoay 0° và 180° vì thiếu bộ xoay mọi góc.")
            else:
                self.alerts.append("Chưa có bộ xoay mọi góc. Đã dùng chế độ Tự do (0° và 180°).")
        self.constraints = req.get("constraints", [])
        self.initial = req.get("initial")
        self.large_sets = req.get("large_sets", False) and not self.single and self.initial is None
        if self.large_sets and self.order.angle_locks:
            self.alerts.append(planner.ROW_ANGLE_ALERT)
        self.limit = 1 if self.single or self.initial else 3
        self.publish = publish
        self.stop = stop or (lambda: False)
        self.accepted = []
        self.failures = Counter()
        self.threads = min(16, len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1)

    def elapsed(self):
        return time.monotonic()-self.start

    def left(self):
        return max(0., self.deadline-time.monotonic())

    def check(self, result, mix):
        return self.checker.check(result, rotation=self.order.rotation, limits=self.order.limits,
                                  mix=by_size(mix) if self.single else None,
                                  constraints=self.constraints, angles=self.req.get("angles"), elapsed_s=self.elapsed())

    def accept(self, name, result, key, mix=None):
        score = self.check(result, mix)
        if not score["valid"]:
            self.failures.update(score["errors"])
            return False
        value = -score["utilization_pct"]
        if any(k == key and v <= value + 1e-11 for v, k, _ in self.accepted):
            return False

        for v, _, row in self.accepted:
            if abs(value-v) < 1e-11 and layout_key(result, score) == layout_key(row["result"], row["score"]):
                return False
        keep = [(v, k, row) for v, k, row in self.accepted if key != k]
        if len(keep) >= self.limit and value >= keep[-1][0] - 1e-11:
            return False
        keep.append((value, key, dict(name=name, result=result, score=score)))
        keep.sort(key=lambda entry: entry[0])
        self.accepted = keep[:self.limit]
        if self.publish:
            self.publish(self.response())
        return True

    def response(self):
        if not self.accepted:
            detail = self.failures.most_common(1)
            message = detail[0][0] if detail else "Thử tăng thời gian hoặc kiểm tra giới hạn bàn cắt."
            raise ValueError("Chưa tìm được phương án hợp lệ. " + message)
        elapsed = self.elapsed()
        candidates = [dict(row, score=dict(row["score"], elapsed_s=elapsed))
                      for _, _, row in self.accepted]
        markers = [m for c in candidates for m in c["score"]["markers"]]
        limits = dict(zip(KEYS, (max(max(m["spreads"]) for m in markers),
                                 max(sum(m["mix"].values()) for m in markers),
                                 math.ceil(max(m["length_mm"] for m in markers)))))
        limits.update(self.order.limits)
        warnings = list(self.alerts)
        if len(candidates) < self.limit:
            warnings.append(f"Đã tìm được {len(candidates)}/3 phương án khác nhau trong điều kiện hiện tại.")
        response = dict(task="marker" if self.single else "order", rotation=self.order.rotation,
                        limits=limits, warnings=warnings, best=0, candidates=candidates)
        if self.continuous:
            response["outside_brief"] = True
        if self.row_search:
            response["row_search"] = self.row_search
        return response

    def suggestions(self, rotate=False):
        order = self.order
        units = unit_mixes(order.demand)
        frontier = [tuple(int(n > 0) for n in order.demand)] + units
        mix = [0]*4
        for t in range(min(sum(order.demand), 9)):
            i = max(range(4), key=lambda k: order.demand[k]/(1+mix[k]))
            mix[i] += 1
            frontier.append(tuple(mix))
        choices = [m for m in dict.fromkeys(frontier) if order.fits_bounds(m) and (rotate or all(
            not n or all(order.shapes[i].height <= order.width + 1e-8 and
                         order.shapes[i].width <= order.max_length + 1e-8
                         for i in order.by_size[k]) for k, n in enumerate(m)))]
        if not choices:
            raise ValueError("Không có cỡ nào đáp ứng khổ vải và giới hạn bàn cắt.")
        return choices

    def stopped(self):
        return self.stop() or self.left() <= 0

    def turned_item(self, item):
        if item.angle != -1:
            return item
        i = item.shape
        if i not in self.turns:
            self.turns[i] = self.order.shapes[i].short_angle(self.order.width, self.order.max_length)
        return item._replace(angle=self.turns[i])

    def preview_order(self, rotate=False):
        order = self.order
        cap = order.limits.get("max_layers")
        plans = preview_mixes(order)
        singles = next(plans)
        for mix, _ in singles:
            order.validate_mix(mix)

        @cache
        def layout(mix, variant):
            items = order.items(mix)
            if rotate:
                items = tuple(self.turned_item(it) for it in items)
                if variant % 2:
                    items = tuple(it._replace(angle=(it.angle + 180) % 360)
                                  if order.angles[it.shape] == -1 else it for it in items)
            poses = pack(order, items, variant, self.seed + variant)
            rows = order.placements(0, items, poses)
            if math.isfinite(order.max_length) and any(
                    x > order.max_length + 1e-8 for row in rows for x, _ in row["vertices"]):
                return None
            return rows

        def offer(plan, variant):
            markers, placements = [], []
            for mid, (mix, count) in enumerate(plan, 1):
                # Each size may need a different packing order on a short table.
                for attempt in (variant, *range(7)):
                    rows = layout(mix, attempt)
                    if rows or self.stopped():
                        break
                if not rows:
                    return
                markers.append(dict(marker_id=mid, spreads=master.split_spreads(count, cap)))
                placements.extend(dict(p, marker_id=mid) for p in rows)
            name = "Xoay theo cạnh rập" if rotate else "Tách cỡ" if plan == singles else "Ghép bộ"
            self.accept(name, dict(markers=markers, placements=placements), ("preview", tuple(plan), variant, rotate))

        offer(singles, 0)
        for plan in plans:
            if self.stopped():
                return
            offer(plan, 0)
            if len(self.accepted) == self.limit:
                break
        if not rotate and not self.accepted and self.left() < 5 and math.isfinite(order.max_length):
            self.fit_short_table(singles, layout)
        for variant in range(1, 7):
            if len(self.accepted) >= self.limit or self.stopped():
                return
            offer(singles, variant)

    def fit_short_table(self, singles, layout):
        """Only build native contact tables for sizes that need polygon packing."""
        order = self.order
        cap = order.limits.get("max_layers")
        markers, choices = [], []
        for mid, (mix, count) in enumerate(singles, 1):
            rows = [r for v in range(7) if (r := layout(mix, v))]
            if not rows and self.left() > .1 and not self.stopped():
                job = native.Job(order.inp, MODES[order.rotation], cap, 1, order.max_length,
                                 order.angle_locks, order=by_size(mix))
                with native.Core(job, self.threads, self.seed, self.stopped) as core:
                    ids = [core.marker((1,), v) for v in range(3)]
                    core.ready()
                    seconds = self.left() * .8 / (len(singles) - mid + 1)
                    rows = [core.placements(k) for k, (ok, _) in core.feasible(ids, seconds).items() if ok]
            if not rows:
                size = SIZES[mix.index(1)]
                self.failures.update([f"Chưa xếp được một bộ cỡ {size} trên bàn dài {order.max_length:g} mm."])
                return
            markers.append(dict(marker_id=mid, spreads=master.split_spreads(count, cap)))
            choices.append(rows)
        for v in range(3):
            placements = [dict(p, marker_id=mid) for mid, rows in enumerate(choices, 1) for p in rows[v % len(rows)]]
            self.accept("Tách cỡ", dict(markers=markers, placements=placements), ("table", v))

    def alternatives(self):
        """Keep a feasible layout and vary spreads or the choice of selvage."""
        if not self.accepted or len(self.accepted) >= self.limit:
            return
        base = self.accepted[0][2]["result"]
        cap = self.order.limits.get("max_layers")
        for i, marker in enumerate(base["markers"]):
            layers, parts = sum(marker["spreads"]), len(marker["spreads"])
            for n in range(parts + 1, min(parts + 2, layers) + 1):
                markers = base["markers"].copy()
                markers[i] = dict(marker, spreads=master.split_spreads(layers, cap, n))
                self.accept("Chia bàn trải", dict(base, markers=markers), ("split", i, n))
                if len(self.accepted) >= self.limit or self.stopped():
                    return
        for _, _, candidate in self.accepted:
            self.align_layout(candidate["result"])
            if len(self.accepted) >= self.limit or self.stopped():
                return

    def align_layout(self, base):
        bounds = {}
        for p in base["placements"]:
            ys = [y for _, y in p["vertices"]]
            lo, hi = bounds.get(p["marker_id"], (self.order.width, 0))
            bounds[p["marker_id"]] = min(lo, min(ys)), max(hi, max(ys))
        for fraction, label in ((1, "Sát biên trên"), (.5, "Giữa khổ vải"), (0, "Sát biên dưới")):
            shifts = {mid: fraction * (self.order.width - hi + lo) - lo for mid, (lo, hi) in bounds.items()}
            if all(abs(dy) < .01 for dy in shifts.values()):
                continue
            rows = [dict(p, vertices=[[x, y + shifts[p["marker_id"]]] for x, y in p["vertices"]])
                    for p in base["placements"]]
            self.accept(label, dict(base, placements=rows), ("offset", fraction))
            if len(self.accepted) >= self.limit or self.stopped():
                return

    def edit(self):
        target = self.req["target_marker"]
        mix, items, poses = self.order.edit(self.initial, target, self.constraints,
                                           self.checker.piece_angle if self.continuous else None)
        if self.single and self.mix is not None and self.mix != mix:
            raise ValueError("Phối cỡ đã thay đổi. Tạo sơ đồ mới để thay đổi số bộ.")
        self.accept("Bản đã chỉnh", self.initial, 0, mix)
        fixed = {}
        if self.continuous:
            old = [r for r in self.initial["placements"] if r["marker_id"] == target]
            adjusted = []
            for i, item in enumerate(items):
                shape = self.order.shapes[item.shape]
                if item.lock:
                    # Keep the exact supplied coordinates when the lock refers to
                    # the current pose, even after a round trip through native f32.
                    expected = shape.vertices(item.lock)
                    original = old[i]["vertices"]
                    same_pose = math.dist(item.lock, poses[i]) < 1e-8
                    same_points = all(math.dist(a, b) < 1e-8 for a, b in zip(expected, original))
                    fixed[i] = original if same_pose or same_points else expected
                elif item.angle == -1 and (shape.height > self.order.width or shape.width > self.order.max_length):
                    # A valid edit may require a non-axis-aligned orientation
                    # even when only its position was unlocked.
                    current = shape.turned(poses[i][2])
                    if current.height <= self.order.width and current.width <= self.order.max_length:
                        item = item._replace(angle=poses[i][2])
                    else:
                        item = self.turned_item(item)
                adjusted.append(item)
            items = tuple(adjusted)

        def offer(rows):
            for i, vertices in fixed.items():
                rows[i] = dict(rows[i], vertices=vertices)
            replacements = iter(rows)
            placements = [next(replacements) if r["marker_id"] == target else r
                          for r in self.initial["placements"]]
            self.accept("Giác lại", dict(markers=self.initial["markers"], placements=placements), 0, mix)

        quick = pack(self.order, items, 0, self.seed)
        offer(self.order.placements(target, items, quick))
        if self.left() < .2 or self.stopped() or len(fixed) == len(items):
            return
        limits = self.order.limits
        job = native.Job(self.req["input"], MODES[self.order.rotation], limits.get("max_layers"),
                      limits.get("max_sets"), limits.get("max_length_mm"), self.order.angle_locks, order=by_size(mix))
        lookup = {(p["size"], p["id"]): i for i,p in enumerate(job.pieces)}
        rotated = {}
        specs, start = [], []
        for item, current in zip(items, poses):
            shape = self.order.shapes[item.shape]
            idx = lookup[shape.size, shape.pid]
            if item.angle not in (-1, 0, 180):
                # The core can place an arbitrary angle as a new, unturned
                # template. Other copies retain their original rotation masks.
                key = idx, item.angle
                if key not in rotated:
                    rotated[key] = len(job.pieces)
                    job.pieces.append(dict(job.pieces[idx], vertices=shape.turned(item.angle).points))
                idx = rotated[key]
                rotation = 1
            else:
                rotation = {-1: 3, 0: 1, 180: 2}[item.angle]
            spec = (idx, item.set_id - 1, rotation)
            vertices = shape.vertices(item.lock or current)
            pose = native.pose(job.pieces[idx]["vertices"], vertices)
            specs.append(spec + (pose,) if item.lock else spec)
            start.append(pose)
        with native.Core(job, self.threads, self.seed, self.stopped) as core:
            marker = core.add("edit", specs)
            if all(p and spec[2] & (2 if p[0] else 1) for spec, p in zip(specs, start)):
                core.start_from(marker, start)
            if self.left() < .08:
                return
            core.race([[(marker, 1)]], self.left() - .06)
            rows = core.placements(marker)
        if len(rows) == len(items):
            offer([dict(row, marker_id=target, set_id=item.set_id) for row, item in zip(rows, items)])

    def preview_marker(self, rotate=False):
        for mix in [self.mix] if self.mix else self.suggestions(rotate):
            items = self.order.items(mix)
            if rotate:
                try:
                    items = tuple(self.turned_item(it) for it in items)
                except ValueError as exc:
                    self.failures.update([str(exc)])
                    continue
            poses = pack(self.order, items, 0, self.seed)
            result = dict(markers=[dict(marker_id=1, spreads=[1])],
                          placements=self.order.placements(1, items, poses))
            self.accept("Xoay theo cạnh rập" if rotate else "Phối cỡ", result, 0, mix)
            if self.stopped():
                return

    def search(self):
        if self.initial is not None:
            self.edit()
            return
        if self.single:
            self.preview_marker()
        else:
            self.preview_order()
            if self.left() >= 5 and not self.stopped():
                self.alternatives()
        if self.left() < 5 or self.stopped():
            return
        limits = self.order.limits
        kw = dict(mode=MODES[self.order.rotation], max_sets=limits.get("max_sets"),
                  max_length=limits.get("max_length_mm"), threads=self.threads,
                  angle_locks=self.order.angle_locks, seed=self.seed, seconds=self.left(), stop=self.stopped)
        if self.single:
            ratio = by_size(self.mix) if self.mix else None
            answer = planner.solve_fixed_ratio(self.order.inp, ratio, **kw)
        else:
            try:
                answer = planner.solve_order(self.order.inp, max_plies=limits.get("max_layers"),
                                             large_sets=self.large_sets, requested_seconds=self.duration, **kw)
            except (OSError, RuntimeError):
                if not self.large_sets or not self.accepted:
                    raise
                self.alerts.append("Tối ưu sâu bị gián đoạn. Đã giữ các phương án đã kiểm tra.")
                return
        self.row_search = answer.get("row_search")
        if self.large_sets:
            self.alerts.extend(a for a in answer.get("alerts", []) if a not in self.alerts)
        self.failures.update(answer.get("reasons", []))
        label = "Tối ưu sơ đồ" if self.single else "Tối ưu toàn đơn"
        for i, plan in enumerate(answer["plans"]):
            if self.stop():
                return
            if not plan["valid"]:
                continue
            mix = parse_mix(plan["markers"][0]["ratio"]) if self.single else None
            self.accept(label + " · " + plan["name"], plan["result"], ("plan", i), mix)

    def refine_turns(self):
        # Prioritize consumed fabric and give most time to the leading plan.
        work = []
        for rank, (_, key, row) in enumerate(self.accepted):
            for marker in row["score"]["markers"]:
                weight = marker["layers"] * marker["length_mm"] / (rank + 1)**2
                work.append((weight, key, marker))
        work.sort(key=lambda entry: -entry[0])
        remaining = sum(weight for weight, _, _ in work)
        for weight, key, marker in work:
            if self.stopped() or self.left() < .08:
                return
            seconds = self.left() * weight / remaining
            remaining -= weight
            if seconds < .08:
                continue
            row = next((r for _, k, r in self.accepted if k == key), None)
            if row is None:
                continue
            base = row["result"]
            placements = base["placements"]
            ids = [i for i, p in enumerate(placements) if p["marker_id"] == marker["marker_id"]]
            mix = parse_mix(marker["mix"]) if self.single else None
            proposals = turn.improve(self.order, [placements[i] for i in ids],
                                     [row["score"]["angles"][i] for i in ids], marker["length_mm"],
                                     seconds, self.threads, self.seed, self.stopped)
            for changed in proposals:
                updated = placements.copy()
                for i, piece in zip(ids, changed, strict=True):
                    updated[i] = piece
                self.accept("Tối ưu mọi góc", dict(base, placements=updated), key, mix)

    def search_any(self):
        if self.initial is not None or not self.can_turn:
            self.search()
            return
        # Never discard an accepted half-turn solution. Temporarily shorten
        # the first deadline so its native watchdog leaves time for Sparrow.
        order = self.order
        demand = self.mix or order.demand
        fits = [all(order.shapes[i].height <= order.width + 1e-8 and
                    order.shapes[i].width <= order.max_length + 1e-8 for i in order.by_size[k])
                for k, count in enumerate(demand) if count]
        if (any(fits) if self.single and not self.mix else all(fits)):
            end = self.deadline
            self.deadline -= min(.32 * self.left(), max(0., self.left() - 5.1))
            try:
                self.search()
            except (OSError, RuntimeError):
                if not self.stopped():
                    raise
            finally:
                self.deadline = end
        if self.stopped():
            return
        # A quick alternate seed also covers patterns that can fit the table
        # only after turning, for which no half-turn solution exists.
        if self.single:
            self.preview_marker(rotate=True)
        else:
            self.preview_order(rotate=True)
            if not self.stopped():
                self.alternatives()
        if self.accepted and not self.stopped():
            try:
                self.refine_turns()
            except (OSError, RuntimeError, ValueError):
                self.alerts.append("Tối ưu mọi góc bị gián đoạn. Đã giữ phương án đã kiểm tra.")

    def run(self):
        if not self.stop():
            try:
                if self.continuous:
                    self.search_any()
                else:
                    self.search()
            except (OSError, RuntimeError):
                if self.continuous and self.accepted and not self.stopped():
                    self.alerts.append("Bộ giải bị gián đoạn. Đã giữ phương án đã kiểm tra.")
                elif not self.stopped():
                    raise
        if self.limit == 3 and not self.stopped():
            self.alternatives()
        return self.response()


def solve(request, **kwargs):
    session = Session(request, **kwargs)
    session.deadline -= min(3.5, .025 * session.duration)
    return session.run()
