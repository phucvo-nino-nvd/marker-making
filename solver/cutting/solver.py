"""Application entry point. Every published candidate has passed the independent checker."""
from __future__ import annotations

import marshal
import math
import time
from collections import Counter
from typing import Callable

from checker import Checker
from . import periodic, turn
from .model import KEYS, Order, by_size, parse_limits, parse_mix, positive
from .quick import pack
from .explore import Portfolio


# Part of the time kept for turning pieces freely after the 0° and 180° search.
TURN_SHARE = .5


def validate_request(req):
    if not isinstance(req, dict):
        raise ValueError("Yêu cầu phải là một đối tượng JSON.")
    if req.get("task", "order") not in ("marker", "order"):
        raise ValueError("Chọn một sơ đồ hoặc lập kế hoạch cắt.")
    if req.get("rotation", "free") not in ("free", "fixed", "set", "any"):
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
    checker = Checker(req.get("input"))
    rotation = req.get("rotation", "free")
    angles = checker.angle_rules(req["angles"], rotation) if "angles" in req else {}
    # Any angle starts from the same 0° and 180° search as the free mode.
    order = Order(req["input"], "free" if rotation == "any" else rotation, limits, angles,
                  turn=rotation == "any")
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
                 start=None, *, options=periodic.Options()):
        self.start = time.monotonic() if start is None else start
        self.checker, self.order, self.mix = validate_request(req)
        self.req = req
        self.rotation = req.get("rotation", "free")
        self.duration = req.get("seconds", 15)
        self.deadline = self.start + self.duration
        self.single = req.get("task") == "marker"
        self.seed = req.get("seed", 223)
        self.constraints = req.get("constraints", [])
        self.angles = req.get("angles")
        self.initial = req.get("initial")
        self.limit = 1 if self.single or self.initial else 3
        self.publish = publish
        self.stop = stop or (lambda: False)
        self.accepted = []
        self.failures = Counter()
        self.periodic = options
        if options != periodic.Options() and not periodic.eligible(self):
            raise ValueError("Ghép dải cần strip, đơn CPU tự do, không có giới hạn hoặc góc đặt trước.")
        self.stats = Counter()
        self.engine = "cutting"
        self.engine_warning = None

    def elapsed(self):
        return time.monotonic()-self.start

    def left(self):
        return max(0., self.deadline-time.monotonic())

    def check(self, result, mix):
        return self.checker.check(result, rotation=self.rotation, limits=self.order.limits,
                                  mix=by_size(mix) if self.single else None,
                                  constraints=self.constraints, angles=self.angles, elapsed_s=self.elapsed())

    def accept(self, name, result, key, mix=None, *, nest_used=0):
        """Replace a version of the same plan, or add a distinct alternative."""
        score = self.check(result, mix)
        if not score["valid"]:
            self.failures.update(score["errors"])
            return False
        if self.engine == "portfolio" and (self.stop() or self.left() <= .08):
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
        keep.append((value, key, dict(name=name, result=result, score=score, nest_used=nest_used)))
        keep.sort(key=lambda entry: entry[0])
        self.accepted = keep[:self.limit]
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
        warnings = [self.engine_warning] if self.engine_warning else []
        if self.req.get("device")=="gpu" and not self.stats["gpu_layouts"] and final:
            warnings.append("CPU đã xử lý đơn này. Chưa có lô CUDA nào hoàn tất trong thời gian đã chọn.")
        if self.order.turn and final and not turn.available():
            warnings.append("Chưa có bộ xoay mọi góc nên máy chỉ dùng 0° và 180°. Vẫn xoay tay được ở Chỉnh tay.")
        if len(candidates) < self.limit and self.engine != "portfolio":
            warnings.append(f"Đã tìm được {len(candidates)}/3 phương án khác nhau trong điều kiện hiện tại.")
        return dict(task="marker" if self.single else "order", rotation=self.rotation,
                    engine=self.engine, nest_trials=self.stats["nest_trials"],
                    nest_markers=self.stats["nest_markers"],
                    limits=limits, warnings=warnings, best=0, candidates=candidates)

    def marker(self):
        order = self.order
        target = self.req.get("target_marker")
        if self.initial is not None:
            mix, items, previous = order.edit(self.initial, target, self.constraints,
                                                self.checker.piece_angle)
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

    def refine_turns(self):
        """Turn pieces freely in the markers that consume the most fabric."""
        target = self.req.get("target_marker")
        work = {}
        for rank, (_, key, row) in enumerate(self.accepted):
            for marker in row["score"]["markers"]:
                mid = marker["marker_id"]
                if self.initial is not None and mid != target:
                    continue
                ids = [i for i, p in enumerate(row["result"]["placements"]) if p["marker_id"] == mid]
                rows = [row["result"]["placements"][i] for i in ids]
                # Plans often share a marker. Improve it once for all of them.
                same = marshal.dumps([(p["size"], p["piece_id"], p["vertices"]) for p in rows])
                entry = work.setdefault(same, [0., marker["length_mm"], rows,
                                               [row["score"]["angles"][i] for i in ids], []])
                entry[0] += marker["layers"] * marker["length_mm"] / (rank+1)**2
                entry[-1].append((key, ids))
        work = sorted(work.values(), key=lambda entry: -entry[0])
        remaining = sum(entry[0] for entry in work)
        improved = False
        for weight, length, rows, angles, uses in work:
            seconds = self.left() * weight / remaining
            remaining -= weight
            if self.stop() or self.left() < .08:
                break
            if seconds < .08:
                continue
            for outlines in turn.improve(self.order, rows, angles, length, seconds, self.seed, self.stop):
                for key, ids in uses:
                    result = next((r["result"] for _, k, r in self.accepted if k == key), None)
                    if result is None:
                        continue
                    placements = result["placements"].copy()
                    for i, vertices in zip(ids, outlines, strict=True):
                        placements[i] = dict(placements[i], vertices=vertices)
                    mix = parse_mix(self.accepted[0][2]["score"]["markers"][0]["mix"]) if self.single else None
                    improved |= self.accept("Xoay mọi góc", dict(result, placements=placements), key, mix)
        self.seed += 1
        return improved

    def run(self):
        locked = any(r.get("marker_id") == self.req.get("target_marker") for r in self.constraints)
        turning = self.order.turn and turn.available() and not locked
        end = self.deadline
        if turning:
            self.deadline -= TURN_SHARE * self.left()
        if self.single or self.initial is not None:
            self.marker()
        else:
            from .planner import plan
            plan(self)
        self.deadline = end
        if turning:
            while self.accepted and self.left() > .3 and not self.stop() and self.refine_turns():
                pass
        return self.response(final=True)


def solve(request, **kwargs):
    from . import order_search, portfolio
    session = Session(request, **kwargs)
    if order_search.supports(session):
        if (session.duration >= portfolio.MIN_SECONDS and portfolio.ready()
                and portfolio.slots() and not portfolio.rust_only()):
            return portfolio.run(session)
        return order_search.run(session)
    return session.run()
