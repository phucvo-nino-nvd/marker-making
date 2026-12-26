"""Application entry point. Every published candidate has passed the independent checker."""
from __future__ import annotations

import math
import time
from collections import Counter
from typing import Callable

from .checker import Checker
from .model import KEYS, Order, by_size, parse_limits, parse_mix, positive
from .quick import pack
from .explore import Portfolio


def validate_request(req, *, check_stats=None):
    if not isinstance(req, dict):
        raise ValueError("Yêu cầu phải là một đối tượng JSON.")
    if req.get("task", "order") not in ("marker", "order"):
        raise ValueError("Chọn một sơ đồ hoặc lập kế hoạch cắt.")
    if req.get("rotation", "free") not in ("free", "fixed", "set"):
        raise ValueError("Chế độ chiều hướng không hợp lệ.")
    if req.get("device", "cpu") not in ("cpu", "gpu"):
        raise ValueError("Thiết bị không hợp lệ.")
    if type(req.get("seed", 223)) is not int or not 0 <= req.get("seed", 223) < 2**63:
        raise ValueError("Seed phải là số nguyên từ 0 đến 2⁶³−1.")
    if not isinstance(req.get("constraints", []), list):
        raise ValueError("Khóa chi tiết phải là một danh sách.")
    if req.get("initial") is None and (req.get("constraints") or req.get("target_marker") is not None):
        raise ValueError("Cần sơ đồ ban đầu để sử dụng khóa.")
    if req.get("initial") is not None and (type(req.get("target_marker")) is not int or req["target_marker"] < 0):
        raise ValueError("Chọn sơ đồ cần giác lại.")
    positive(req.get("seconds", 15), "Thời gian")
    limits = parse_limits(req.get("limits"))
    checker = Checker(req.get("input"), cache_capacity=160 if check_stats is not None else 32,
                      cache_stats=check_stats)
    order = Order(req["input"], req.get("rotation", "free"), limits)
    mix = None
    if req.get("task") == "marker" and req.get("mix") is not None:
        mix = parse_mix(req["mix"])
        order.validate_mix(mix)
    return checker, order, mix


def unit_mixes(demand):
    return [tuple(int(i == j) for i in range(4)) for j, n in enumerate(demand) if n]


def simple_marker(mix, order, items, poses):
    return dict(markers=[dict(marker_id=1, spreads=[1])],
                placements=order.placements(1, items, poses))


class Session:
    def __init__(self, req, publish: Callable | None = None, stop: Callable | None = None,
                 start=None, *, research_population=False):
        self.start = time.monotonic() if start is None else start
        self.stats = Counter()
        self.profile_check = (isinstance(req, dict) and req.get("profile_check") is True
                              and req.get("task", "order") == "order" and req.get("initial") is None)
        self.checker, self.order, self.mix = validate_request(
            req, check_stats=self.stats if self.profile_check else None)
        self.req = req
        self.duration = req.get("seconds", 15)
        self.deadline = self.start + self.duration
        self.profile_duet = (req.get("profile_duet") is True and req.get("task","order")=="order"
                             and req.get("initial") is None and self.duration <= 600)
        # The private 4E launcher may keep the CPU strategy while decoding
        # Population on CUDA. An HTTP request cannot enable this override.
        eligible = (self.profile_duet and self.profile_check and req.get("profile_pair") is True
                    and (req.get("device", "cpu") == "cpu" or research_population is True))
        self.profile_overlap = eligible and req.get("profile_overlap") is True
        self.profile_schedule = eligible and req.get("profile_schedule") is True
        self.search4 = None
        if req.get("search4") is not None:
            from .search4 import MODES
            if (not self.profile_overlap or self.profile_schedule
                    or not isinstance(req["search4"], str) or req["search4"] not in MODES):
                raise ValueError("4A requires the overlap baseline on a new CPU order, up to 600 s.")
            self.search4 = req["search4"]
        if self.profile_overlap:
            self.checker.enable_overlap_reuse(self.stats)
        if self.profile_duet:
            # Account for serializing the final answer and interpreter teardown.
            # Callers measuring cold starts pass the request epoch as start.
            self.stats["wall_reserve_s"] = min(.55, .05*self.duration)
            if self.search4:
                # Four simultaneous long processes can take >1 s to exit
                # after their last publish. Charge that cost to this trial.
                self.stats["wall_reserve_s"] = min(.10*self.duration, 3.0, .72 + .011*self.duration)
            self.deadline -= self.stats["wall_reserve_s"]
        self.single = req.get("task") == "marker"
        self.seed = req.get("seed", 223)
        self.constraints = req.get("constraints", [])
        self.initial = req.get("initial")
        self.limit = 1 if self.single or self.initial else 3
        self.publish = publish
        self.stop = stop or (lambda: False)
        self.accepted = []
        self.failures = Counter()
        self.first_s = None
        self.feasible_s = None
        self.trials = 0

    def elapsed(self):
        return time.monotonic()-self.start

    def left(self):
        return max(0., self.deadline-time.monotonic())

    def check(self, result, mix):
        return self.checker.check(result, rotation=self.order.rotation, limits=self.order.limits,
                                  mix=by_size(mix) if self.single else None,
                                  constraints=self.constraints, elapsed_s=self.elapsed())

    def accept(self, name, result, key, mix=None):
        """Replace a version of the same plan, or add a distinct alternative."""
        self.trials += 1
        score = self.check(result, mix)
        if not score["valid"]:
            self.failures.update(score["errors"])
            return False
        value = -score["utilization_pct"]
        if any(k == key and v <= value + 1e-11 for v, k, _ in self.accepted):
            return False
        # Different generation paths can return exactly the same layout.
        if any(abs(value-v)<1e-11 and result==row["result"] for v,k,row in self.accepted):
            return False
        keep = [(v, k, row) for v, k, row in self.accepted if key != k]
        if len(keep) >= self.limit and value >= keep[-1][0] - 1e-11:
            return False
        keep.append((value, key, dict(name=name, result=result, score=score)))
        keep.sort(key=lambda entry: entry[0])
        self.accepted = keep[:self.limit]
        if self.first_s is None:
            self.first_s = self.elapsed()
        if len(self.accepted) == self.limit and self.feasible_s is None:
            self.feasible_s = self.elapsed()
        if self.publish:
            self.publish(self.response())
        return True

    def response(self,final=False):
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
        warnings = []
        if self.req.get("device")=="gpu" and not self.stats["gpu_layouts"] and final:
            warnings.append("CPU đã xử lý đơn này. Chưa có lô CUDA nào hoàn tất trong thời gian đã chọn.")
        if len(candidates) < self.limit:
            warnings.append(f"Đã tìm được {len(candidates)}/3 phương án khác nhau trong điều kiện hiện tại.")
        return dict(task="marker" if self.single else "order", rotation=self.order.rotation,
                    limits=limits, warnings=warnings, best=0, candidates=candidates)

    def marker(self):
        order = self.order
        target = self.req.get("target_marker")
        if self.initial is not None:
            mix, items, previous = order.edit(self.initial, target, self.constraints)
            if self.single and self.mix is not None and self.mix != mix:
                raise ValueError("Phối cỡ đã thay đổi. Tạo sơ đồ mới để thay đổi số bộ.")
            self.accept("Bản đã chỉnh", self.initial, 0, mix)
            choices = [mix]
        else:
            choices = [self.mix] if self.mix else self.suggestions()
        # Keep a separate incumbent for each mix. Compare different mixes
        # by area / length and a single mix by its actual length.
        states = {}
        for m in choices:
            current = items if self.initial is not None else order.items(m)
            states[m] = [current, previous if self.initial is not None else None, math.inf, 0]

        def offer(m, poses, method):
            if poses is None:
                return
            current = states[m][0]
            length = max(x+order.shapes[it.shape].width
                         for it, (x, y, _) in zip(current, poses))
            if length>=states[m][2]-1e-8 or length>order.max_length+1e-8:
                return
            if self.initial is None:
                result = simple_marker(m, order, current, poses)
            else:
                edited = iter(order.placements(target, current, poses))
                result = dict(markers=self.initial["markers"],
                              placements=[next(edited) if r["marker_id"] == target else r
                                          for r in self.initial["placements"]])
            if self.accept(method, result, 0, m):
                states[m][1:3] = poses, length
            elif self.initial is None and self.check(result, m)["valid"]:
                states[m][1:3] = poses, length

        if self.initial is not None and self.accepted:
            states[mix][2] = max(x+order.shapes[it.shape].width
                                 for it,(x,y,_) in zip(items,previous))
        for m in choices:
            offer(m,pack(order,states[m][0],0,self.seed),"Phối cỡ")
            if self.accepted or self.left()<=0:
                break
        with Portfolio(self) as search:
            k = 0
            while self.left()>.003 and not self.stop():
                if k<len(choices):
                    m=choices[k]
                elif k%4==0:
                    m=search.rng.choice(choices)
                else:
                    m=min(choices,key=lambda r: states[r][2]/order.ideal(r))
                current, previous, length, attempt=states[m]
                if attempt%13==11 and previous is not None and search.workers:
                    offer(m, search.polish(current,previous), "Nén sơ đồ")
                else:
                    for p in search.batch(current,attempt,previous):
                        offer(m,p,"Giác lại" if self.initial else "Phối cỡ")
                states[m][3] += 1
                k += 1
                # A geometric bound, not an arbitrary utilization threshold.
                if (len(choices)==1 and self.accepted and states[m][2] <= max(
                        order.ideal(m),max(order.shapes[it.shape].width for it in current))+1e-8):
                    break

    def suggestions(self):
        """One per requested size, singles and larger groups near the order mix."""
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

    def run(self):
        if self.single or self.initial is not None:
            self.marker()
        else:
            from .planner import plan
            plan(self)
        return self.response(final=True)


def solve(request, **kwargs):
    return Session(request, **kwargs).run()
