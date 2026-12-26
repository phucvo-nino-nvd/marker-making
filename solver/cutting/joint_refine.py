"""Two controlled extensions of Joint: near ties and short remeasurements."""
from __future__ import annotations

import time

from . import master
from .joint4 import Joint, estimates


class JointRefine(Joint):
    def __init__(self, planner):
        super().__init__(planner)
        self.near_checks = 0
        self.new = set()
        self.follow = ()
        self.retry = None
        self.watch_columns = set()
        self.watch_plans = set()

    def _best(self):
        return self.p.s.accepted[0][2]["score"]["length_mm"]

    def _margin(self, mix, layers, length):
        # A short burst must plausibly make up the entire deficit on one
        # side. The area bound is hard, the two discounts are heuristics.
        slack = max(0., length - self.p.order.ideal(mix))
        return layers * min(.04*length, .25*slack)

    def _near(self):
        p = self.p
        plans = []
        missing = {}
        for plan in self._plans():
            fresh = [(m, h) for m, h in plan if m not in p.lengths]
            if fresh and not any(p.attempts[m] for m, _ in fresh):
                plans.append((plan, fresh))
                missing.update(fresh)
        if not plans or p.s.left() < 2. or p.s.stop():
            return ()
        predicted = estimates(p, list(missing))
        if not predicted:
            return ()
        values = {**predicted, **p.lengths}
        ref = self._best()
        best, chosen = 0., ()
        for plan, fresh in plans:
            if any(predicted[m] > p.order.max_length for m, _ in fresh):
                continue
            gap = master.cost(plan, values) - ref
            if gap > .015*ref:
                continue
            room = max(self._margin(m, h, predicted[m]) for m, h in fresh)
            merit = room - gap - .0005*ref
            if merit > best:
                best, chosen = merit, plan
        return chosen

    def _pick(self):
        plan = super()._pick()
        if (not plan and self.bursts < 2 and self.near_checks < 2
                and self.p.s.left() >= 3. and not self.p.s.stop()):
            self.near_checks += 1
            plan = self._near()
            if plan:
                self.p.stats["joint_near"] += 1
        self.new = {m for m, _ in plan if m not in self.p.lengths}
        return plan

    def _finish(self):
        plan = self.plan
        super()._finish()
        self.watch_plans.add(plan)
        self.follow = plan
        self.side = None
        self.rounds = 0

    def _observe(self):
        # The integer solve can run after .after(). Observe adoption on the
        # next call too, but never attribute that intervening work as savings.
        p = self.p
        if p.warm in self.watch_plans:
            p.stats["joint_warm_plans"] += 1
            self.watch_plans.remove(p.warm)
        for m, _ in p.warm:
            if m in self.watch_columns:
                p.stats["joint_warm_columns"] += 1
                self.watch_columns.remove(m)

    def _side(self):
        p = self.p
        if (p.s.stop() or p.s.left() < 2. or p.warm == self.follow
                or p.stats["joint_refine_s"] >= min(3., .05*p.s.duration)):
            return None
        ref = self._best()
        gap = master.cost(self.follow, p.lengths) - ref
        if gap < 0:
            return None
        # Recheck against the latest incumbent before *each* attempt. Never
        # spend a retry on the already measured anchor or an active column.
        active = dict(p.warm)
        options = [(self._margin(m, h, p.lengths[m]), m)
                   for m, h in self.follow if m in self.new and m not in active
                   and (self.side is None or m == self.side) and p.attempts[m] < 3]
        if options:
            room, m = max(options)
            if room > gap + .0005*ref:
                return m
        return None

    def select(self):
        self._observe()
        if self.follow:
            self.side = self._side()
            if self.side is None:
                self.follow = ()
                self.p.stats["joint_refine_stop"] += 1
                return None
            mix = self.retry = self.side
            self.old = self.p.lengths[mix]
            self.p.stats["joint_refine_calls"] += 1
            self.started = time.monotonic()
        else:
            mix = super().select()
            if mix is None:
                return None
            self.watch_columns.add(mix)
        self.entry = self._best()
        return mix

    def after(self, mix):
        p = self.p
        repeat = mix == self.retry
        if repeat:
            self.retry = None
            self.rounds += 1
            # A long intervening Duet round may have pruned the plan.
            if (self.follow not in p.plan_set and not p.s.stop() and p.s.left() > .5
                    and master.cost(self.follow, p.lengths) < self._best()):
                p.plan_set.add(self.follow)
                p.refresh()
            dt = time.monotonic() - self.started
            self.used += dt
            self.next_time = p.s.elapsed() + max(4., 5*self.used)
            p.stats["joint_refine_s"] += dt
            p.stats["joint_refine_marker_mm"] += dict(self.follow)[mix]*(self.old-p.lengths[mix])
            if self.rounds == 2:
                self.follow = ()
        elif self.current == mix:
            super().after(mix)
            if mix not in p.lengths:
                self.watch_columns.discard(mix)
        else:
            self._observe()
            return
        saved = max(0., self.entry - self._best())
        if saved:
            p.stats["joint_incumbent_hits"] += 1
            p.stats["joint_incumbent_mm"] += saved
            if repeat:
                p.stats["joint_refine_incumbent_mm"] += saved
        self._observe()
