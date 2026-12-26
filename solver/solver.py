from __future__ import annotations

import math
import os
import random
import time
from collections import Counter
from typing import Callable

from final_checker import Checker

from . import master, native, planner
from .model import KEYS, Order, by_size, parse_limits, parse_mix, positive

MODES = {"free": "free_180", "set": "per_set_one_way", "fixed": "all_one_way"}


def validate_request(req):
    if not isinstance(req, dict):
        raise ValueError("Yêu cầu phải là một đối tượng JSON.")
    if req.get("task", "order") not in ("marker", "order"):
        raise ValueError("Chọn một sơ đồ hoặc lập kế hoạch cắt.")
    if req.get("rotation", "free") not in ("free", "fixed", "set"):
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
    order = Order(req["input"], req.get("rotation", "free"), limits)
    mix = None
    if req.get("task") == "marker" and req.get("mix") is not None:
        mix = parse_mix(req["mix"])
        order.validate_mix(mix)
    return checker, order, mix


def unit_mixes(demand):
    return [tuple(int(i == j) for i in range(4)) for j, n in enumerate(demand) if n]


def pack(order, items, variant=0, seed=223):
    shapes, W = order.shapes, order.width
    rng = random.Random(seed)
    heights = [(0., W, 0.)]
    poses = [it.lock for it in items]
    ids = [i for i, it in enumerate(items) if it.lock is None]
    a = [shapes[it.shape] for it in items]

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
        self.constraints = req.get("constraints", [])
        self.initial = req.get("initial")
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
                                  constraints=self.constraints, elapsed_s=self.elapsed())

    def accept(self, name, result, key, mix=None):
        score = self.check(result, mix)
        if not score["valid"]:
            self.failures.update(score["errors"])
            return False
        value = -score["utilization_pct"]
        if any(k == key and v <= value + 1e-11 for v, k, _ in self.accepted):
            return False

        if any(abs(value-v)<1e-11 and result==row["result"] for v,k,row in self.accepted):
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
        if self.row_search:
            response["row_search"] = self.row_search
        return response

    def suggestions(self):
        order = self.order
        units = unit_mixes(order.demand)
        frontier = [tuple(int(n > 0) for n in order.demand)] + units
        mix = [0]*4
        for t in range(min(sum(order.demand), 9)):
            i = max(range(4), key=lambda k: order.demand[k]/(1+mix[k]))
            mix[i] += 1
            frontier.append(tuple(mix))
        choices = [m for m in dict.fromkeys(frontier) if order.fits_bounds(m) and all(
            not n or all(order.shapes[i].height <= order.width + 1e-8 and
                         order.shapes[i].width <= order.max_length + 1e-8
                         for i in order.by_size[k]) for k, n in enumerate(m))]
        if not choices:
            raise ValueError("Không có cỡ nào đáp ứng khổ vải và giới hạn bàn cắt.")
        return choices

    def stopped(self):
        return self.stop() or self.left() <= 0

    def preview_order(self):
        layouts = []
        for mid, mix in enumerate(unit_mixes(self.order.demand), 1):
            self.order.validate_mix(mix)
            items = self.order.items(mix)
            poses = pack(self.order, items, 0, self.seed)
            rows = self.order.placements(mid, items, poses)
            layouts.append((mid, self.order.demand[mix.index(1)], rows))
        cap = self.order.limits.get("max_layers")
        for extra in range(3):
            markers = []
            placements = []
            for mid, count, rows in layouts:
                parts = len(master.split_spreads(count, cap)) + extra
                markers.append(dict(marker_id=mid, spreads=master.split_spreads(count, cap, parts)))
                placements.extend(rows)
            self.accept("Tách cỡ", dict(markers=markers, placements=placements), ("preview", extra))
            if self.left() >= 5 or self.stopped():
                break

    def edit(self):
        target = self.req["target_marker"]
        mix, items, poses = self.order.edit(self.initial, target, self.constraints)
        if self.single and self.mix is not None and self.mix != mix:
            raise ValueError("Phối cỡ đã thay đổi. Tạo sơ đồ mới để thay đổi số bộ.")
        self.accept("Bản đã chỉnh", self.initial, 0, mix)

        def offer(rows):
            replacements = iter(rows)
            placements = [next(replacements) if r["marker_id"] == target else r
                          for r in self.initial["placements"]]
            self.accept("Giác lại", dict(markers=self.initial["markers"], placements=placements), 0, mix)

        quick = pack(self.order, items, 0, self.seed)
        offer(self.order.placements(target, items, quick))
        if self.left() < .2 or self.stopped():
            return
        limits = self.order.limits
        job = native.Job(self.req["input"], MODES[self.order.rotation], limits.get("max_layers"),
                      limits.get("max_sets"), limits.get("max_length_mm"), [], order=by_size(mix))
        lookup = {(p["size"], p["id"]): i for i,p in enumerate(job.pieces)}
        specs, start = [], []
        for item, current in zip(items, poses):
            shape = self.order.shapes[item.shape]
            idx = lookup[shape.size, shape.pid]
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

    def search(self):
        if self.initial is not None:
            self.edit()
            return
        if self.single:
            for mix in [self.mix] if self.mix else self.suggestions():
                items = self.order.items(mix)
                poses = pack(self.order, items, 0, self.seed)
                result = dict(markers=[dict(marker_id=1, spreads=[1])],
                              placements=self.order.placements(1, items, poses))
                self.accept("Phối cỡ", result, 0, mix)
                if self.stopped():
                    return
        else:
            self.preview_order()
        if self.left() < 5 or self.stopped():
            return
        limits = self.order.limits
        kw = dict(mode=MODES[self.order.rotation], max_sets=limits.get("max_sets"),
                  max_length=limits.get("max_length_mm"), threads=self.threads,
                  seed=self.seed, seconds=self.left(), stop=self.stopped)
        if self.single:
            ratio = by_size(self.mix) if self.mix else None
            answer = planner.solve_fixed_ratio(self.req["input"], ratio, **kw)
        else:
            answer = planner.solve_order(self.req["input"], max_plies=limits.get("max_layers"),
                                         large_sets=self.req.get("large_sets", False), **kw)
        self.row_search = answer.get("row_search")
        if self.req.get("large_sets"):
            self.alerts = answer.get("alerts", [])
        self.failures.update(answer.get("reasons", []))
        label = "Tối ưu sơ đồ" if self.single else "Tối ưu toàn đơn"
        for i, plan in enumerate(answer["plans"]):
            if self.stop():
                return
            if not plan["valid"]:
                continue
            mix = parse_mix(plan["markers"][0]["ratio"]) if self.single else None
            self.accept(label + " · " + plan["name"], plan["result"], ("plan", i), mix)

    def run(self):
        if not self.stop():
            try:
                self.search()
            except (OSError, RuntimeError):
                if not self.stopped():
                    raise
        return self.response()


def solve(request, **kwargs):
    session = Session(request, **kwargs)
    session.deadline -= min(3.5, .025 * session.duration)
    return session.run()
