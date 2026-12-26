"""Budgeted longest-path neighbourhood for verified warm markers."""
from __future__ import annotations

import random
import time


class Compact:
    def __init__(self, planner):
        self.p = planner
        self.rng = random.Random(planner.s.seed)
        self.tried = {}

    def candidate(self):
        p = self.p
        picks = []
        for mix, layers in p.warm:
            items = p.items[mix]
            if not 2 <= len(items) <= 256 or any(it.lock is not None for it in items):
                continue
            length = p.lengths[mix]
            bound = max(p.order.ideal(mix), max(p.order.shapes[it.shape].width for it in items))
            # A repeated attempt has lower priority until this marker changes.
            previous, count = self.tried.get(mix, (None, 0))
            count = count if previous == length else 0
            if length > bound + 1e-6 and count < 3:
                picks.append((layers * (length - bound) / (1 + count), mix, layers, count))
        return max(picks)[1:] if picks else None

    def step(self, search, seconds):
        p = self.p
        s, stats = p.s, p.stats
        end = time.monotonic() + min(seconds, s.left() - p._tail())
        if len(s.accepted) < 3 or not search.workers or s.stop():
            return False
        pick = self.candidate()
        if not pick:
            stats["compact4_skipped"] += 1
            return False
        mix, layers, count = pick
        check = max(.012, 1.25 * stats["marker_check_ema_s"])
        emit = max(.015, min(.10, stats["plan_emit_max_s"]))
        budget = end - time.monotonic() - check - emit
        if budget < .02:
            stats["compact4_deferred"] += 1
            return False
        old = p.lengths[mix]
        self.tried[mix] = old, count + 1
        stats["compact4_calls"] += 1
        poses = search.workers[0].search(p.items[mix], self.rng.getrandbits(63),
                                         18, 9, budget, p.cols[mix].poses)
        if poses is None:
            return False
        if (s.stop() or end - time.monotonic() < check
                or p._near_limit(max(p._tail(), 1.25 * stats["marker_check_max_s"]))):
            stats["compact4_clipped"] += 1
            return False
        if not p.update(mix, poses):
            stats["compact4_rejected"] += 1
            return False
        p.best_unconstrained[mix] = p.lengths[mix], poses
        p.stall[mix] = 0
        stats["compact4_improved"] += 1
        stats["compact4_layer_mm"] += layers * (old - p.lengths[mix])
        if not s.stop() and end - time.monotonic() >= emit * .75 and not p._near_limit(p._tail()):
            p.refresh()
        else:
            stats["compact4_pending"] += 1
        return True
