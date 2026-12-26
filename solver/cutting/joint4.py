"""Price whole integer exchanges, then measure their missing markers together."""
from __future__ import annotations

import math
import time

import numpy as np

from . import master


def pairs(target, columns, cap):
    """Find h*a + g*b == target among distinct admissible mixes.

    At least one term supplies half the products. Enumerating only those first
    terms removes a great deal of work without losing interior layer counts.
    A nonzero residual r can only be covered by a multiple of r / gcd(r).
    Return None on resource limits, distinct from finding no pairs.
    """
    total = sum(target)
    if not columns or total < 2:
        return ()
    if total > 10**7 or len(columns) > 4096:
        return None
    a = np.asarray(columns, dtype=np.int64)
    n = a.sum(axis=1)
    low = (total + 2*n - 1) // (2*n)
    high = np.where(a > 0, target // np.maximum(a, 1), total).min(axis=1)
    count = np.maximum(0, high - low + 1)
    rows = int(count.sum())
    if rows > 120000:
        return None
    index = np.repeat(np.arange(len(a)), count)
    layers = np.arange(rows) + (low + count - count.cumsum())[index]
    left = target - a[index] * layers[:, None]
    gcd = np.gcd.reduce(left, axis=1)
    feasible = np.flatnonzero((gcd > 0) & (left.sum(axis=1) <= cap*gcd))
    allowed = set(columns)
    plans = set()
    for j in feasible:
        m, h = columns[index[j]], int(layers[j])
        d = int(gcd[j])
        unit = (left[j] // d).tolist()
        for f in range(1, min(d, cap // sum(unit)) + 1):
            if d % f:
                continue
            other = tuple(f*x for x in unit)
            if m != other and other in allowed:
                plans.add(tuple(sorted(((m, h), (other, d//f)))))
        if len(plans) > 4096:
            return None
    return tuple(sorted(plans))


def estimates(p, missing):
    """Estimate achievable loss, using only this order's checked geometry."""
    ideal = p.order.ideal
    measured = [m for m in p.lengths if sum(m) > 1]
    if not measured:
        return {}
    # Preserve both early constructions and recent attempts. Features are
    # grade fractions and log size, as in the existing one-column oracle.
    if len(measured) > 96:
        measured = measured[:48] + measured[-48:]
    loss = np.array([p.lengths[m]/ideal(m) - 1 for m in measured])
    features = p.pricing.features
    known = features(np.asarray(measured, dtype=float))
    result = {}
    for start in range(0, len(missing), 128):
        group = missing[start:start+128]
        x = features(np.asarray(group, dtype=float))
        dist = ((x[:, None, :] - known[None, :, :])**2).sum(axis=2)
        k = min(9, len(known))
        idx = np.argpartition(dist, k-1, axis=1)[:, :k]
        # A good nearby marker is a better target for sustained work than
        # the average first placement. This is a heuristic, never an LP bound.
        frontier = np.sort(loss[idx], axis=1)[:, k//5]
        for mix, waste in zip(group, frontier):
            result[mix] = ideal(mix) * (1 + max(0., float(waste) - .008))
    return result


class Joint:
    """One short burst per exchange. All normal validation stays in Planner."""

    def __init__(self, planner):
        self.p = planner
        self.cache = {}
        self.next_time = 0.
        self.bursts = 0
        self.plan = ()
        self.current = None

    def _covers(self, target):
        if target not in self.cache:
            p = self.p
            # Keep the full-order lookup plus the latest residuals.
            if len(self.cache) >= 4:
                del self.cache[next(t for t in self.cache if t != p.target)]
            found = pairs(target, p.pricing.columns + p.units, p.pricing.cap)
            if found is None:
                p.stats["joint_limit"] += 1
            self.cache[target] = found or ()
            p.stats["joint_pairs"] += len(self.cache[target])
        return self.cache[target]

    def _plans(self):
        p = self.p
        yield from self._covers(p.target)
        if len(p.warm) < 2 or p.s.stop() or p.s.left() < 2.:
            return
        # Retain a particularly efficient marker. When it dominates the
        # order, free half its layers as well, leaving room for two new mixes.
        ideal = p.order.ideal
        m, h = min(p.warm, key=lambda z: p.lengths[z[0]] / ideal(z[0]))
        if h*ideal(m) > .65*ideal(p.target):
            h //= 2
        if not h:
            return
        rest = master.residual(p.target, m, h)
        for pair in self._covers(rest):
            if all(a != m for a, _ in pair):
                yield tuple(sorted(pair + ((m, h),)))

    def _pick(self):
        p = self.p
        known = p.lengths
        plans = []
        missing = {}
        for plan in self._plans():
            unseen = [(a, h) for a, h in plan if a not in known]
            if not unseen or any(p.attempts[a] for a, _ in unseen):
                continue
            plans.append((plan, unseen))
            for a, _ in unseen:
                missing[a] = sum(n*c for n, c in zip(a, p.order.counts))
        if not plans or p.s.stop() or p.s.left() < 2.:
            return ()
        projected = estimates(p, list(missing))
        if not projected:
            return ()
        lengths = {**projected, **known}
        incumbent = master.cost(p.warm, known)
        best, chosen = 0., ()
        for plan, unseen in plans:
            if any(projected[a] > p.order.max_length for a, _ in unseen):
                continue
            gain = incumbent - master.cost(plan, lengths)
            # Pay a material premium for extra placements and superlinear
            # geometry work. A near tie favors opening two new columns.
            work = sum((missing[a]/180.)**1.5 for a, _ in unseen)
            merit = gain/incumbent - .0015*work
            if merit <= 0:
                continue
            if len(unseen) == 2:
                merit += .002
            if merit > best:
                best, chosen = merit, plan
        return chosen

    def select(self):
        p = self.p
        if (not p.warm or p.pricing is None or not p.pricing.columns
                or sum(x > 0 for x in p.target) < 2 or p.s.stop() or p.s.left() < 2.):
            return None
        now = p.s.elapsed()
        if not self.plan:
            if now < self.next_time or self.bursts >= min(8, math.ceil(p.s.duration/20)):
                return None
            self.next_time = now + 4.
            start = time.monotonic()
            self.plan = self._pick()
            p.stats["joint_price_s"] += time.monotonic() - start
            if not self.plan:
                p.stats["joint_pass"] += 1
                return None
            self.bursts += 1
            self.used = 0.
            self.before = master.cost(p.warm, p.lengths)
            p.stats["joint_bursts"] += 1
            if sum(m not in p.lengths for m, _ in self.plan) == 2:
                p.stats["joint_both_new"] += 1
        # Measure the larger share first. The other side has priority on
        # the next call even if the first geometry is initially mediocre.
        pending = [(m, h) for m, h in self.plan if m not in p.lengths]
        if not pending:
            self._finish()
            return None
        if p.s.stop() or p.s.left() < 2.:
            return None
        self.current = max(pending, key=lambda z: p.order.ideal(z[0])*z[1])[0]
        p.stats["joint_calls"] += 1
        self.started = time.monotonic()
        return self.current

    def after(self, mix):
        if self.current != mix:
            return
        self.current = None
        elapsed = time.monotonic() - self.started
        self.used += elapsed
        self.p.stats["joint_geometry_s"] += elapsed
        # Exclude unrelated work, e.g. a long Duet round between partners.
        self.next_time = self.p.s.elapsed() + max(4., 5*self.used)
        if mix not in self.p.lengths:
            self.p.stats["joint_failed"] += 1
            self.plan = ()
            return
        self.p.stats["joint_measured"] += 1
        if all(m in self.p.lengths for m, _ in self.plan):
            self._finish()

    def _finish(self):
        p = self.p
        plan, self.plan = self.plan, ()
        cost = master.cost(plan, p.lengths)
        p.stats["joint_complete"] += 1
        if cost < self.before:
            p.stats["joint_better_at_entry"] += 1
            p.stats["joint_saved_at_entry_mm"] += self.before - cost
        if plan not in p.plan_set:
            p.plan_set.add(plan)
            if (cost < p.s.accepted[-1][2]["score"]["length_mm"]
                    and p.s.left() > .5 and not p.s.stop()):
                p.refresh()
