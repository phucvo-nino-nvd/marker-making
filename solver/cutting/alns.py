"""Adaptive destroy/repair for a high-waste column of the checked order."""
from __future__ import annotations

import math
import random
import time
from collections import Counter


class ALNS:
    """Run only between Portfolio batches, with both native workers idle."""

    # Native style 17 uses 1 + 2 * removal + repair as its levels parameter.
    operators = ("tail_exact", "tail_soft", "ends_exact", "ends_soft",
                 "seam_exact", "seam_soft")

    def __init__(self, planner):
        self.p = planner
        self.rng = random.Random(planner.s.seed ^ 0x414C4E53)
        self.weights = [1.] * len(self.operators)
        self.tried = Counter()
        self.visits = Counter()

    def _pair(self):
        pool = list(range(len(self.operators)))
        chosen = []
        for _ in range(2):
            fresh = [i for i in pool if not self.tried[i]]
            if fresh:
                op = self.rng.choice(fresh)
            else:
                op = self.rng.choices(pool, [self.weights[i] for i in pool])[0]
            chosen.append(op)
            pool.remove(op)
        return chosen

    def _column(self):
        p = self.p
        choices = []
        for mix, layers in p.warm:
            items = p.items[mix]
            if not 2 <= len(items) <= 640 or any(it.lock is not None for it in items):
                continue
            lower = max(p.order.ideal(mix), max(p.order.shapes[it.shape].width for it in items))
            waste = layers * (p.lengths[mix] - lower)
            if waste > 1.e-6:
                choices.append((waste / math.sqrt(1 + self.visits[mix]), mix, layers))
        return max(choices, default=None)

    def _record(self, ops, winner, fraction):
        # Train on checked improvements only. A floor retains exploration.
        for op in ops:
            self.tried[op] += 1
            reward = 1. + min(5., 300. * fraction) if op == winner else 0.
            self.weights[op] = max(.12, .78 * self.weights[op] + .22 * reward)
            self.p.stats["alns_" + self.operators[op]] += 1

    def step(self, search, seconds):
        p, stats = self.p, self.p.stats
        start = time.monotonic()
        if (seconds <= 0. or len(p.s.accepted) < 3 or not p.warm or p.s.stop()
                or len(search.workers) < 2 or search.pool is None):
            return False
        column = self._column()
        if not column:
            return False
        _, mix, layers = column
        items, incumbent = p.items[mix], p.cols[mix].poses
        before = p.lengths[mix]
        # Reserve a marker check and one ordinary refresh, never an IP solve.
        reserve = max(.025, 1.25 * (stats["marker_check_ema_s"] +
                                     max(stats["plan_emit_max_s"], stats["alns_refresh_max_s"])))
        finish = min(start + seconds, time.monotonic() + p.s.left() - p._tail())
        until = finish - reserve - .004
        if until - time.monotonic() < .012 or p._near_limit():
            stats["alns_clipped"] += 1
            return False

        def run(worker, op, seed):
            left = until - time.monotonic()
            if left <= 0.:
                return None
            return worker.search(items, seed, 17, op + 1, left, incumbent)

        self.visits[mix] += 1
        stats["alns_calls"] += 1
        ops = self._pair()
        seed = self.rng.getrandbits(62)
        task = search.pool.submit(run, search.workers[1], ops[1], seed + 1)
        try:
            first = run(search.workers[0], ops[0], seed)
        finally:
            second = task.result()
        stats["alns_trials"] += 2
        trials = []
        for op, poses in zip(ops, (first, second)):
            if poses and len(poses) == len(items):
                length = search.length(items, poses)
                if length < before - 1.e-7:
                    trials.append((length, op, poses))
        stats["alns_shorter"] += len(trials)
        winner = None
        for _, op, poses in sorted(trials):
            if (p.s.stop() or p._near_limit(p._tail() + reserve)
                    or finish - time.monotonic() < .75 * reserve):
                stats["alns_clipped"] += 1
                break
            if not p.update(mix, poses):
                stats["alns_rejected"] += 1
                continue
            winner = op
            p.best_unconstrained[mix] = p.lengths[mix], poses
            p.stall[mix] = 0
            stats["alns_improved"] += 1
            stats["alns_won_" + self.operators[op]] += 1
            stats["alns_saved_mm_at_entry_layers"] += (before - p.lengths[mix]) * layers
            stamp = time.monotonic()
            need = max(.005, stats["alns_refresh_max_s"], stats["plan_emit_max_s"])
            if (not p.s.stop() and not p._near_limit(p._tail() + need)
                    and finish - stamp >= .75 * need):
                prior = p.s.accepted[0][2]["score"]["length_mm"]
                p.refresh()
                stats["alns_refresh_max_s"] = max(stats["alns_refresh_max_s"],
                                                   time.monotonic() - stamp)
                stats["alns_saved_mm"] += prior - p.s.accepted[0][2]["score"]["length_mm"]
            else:
                stats["alns_refresh_clipped"] += 1
            break
        self._record(ops, winner, (before - p.lengths[mix]) / before)
        stats["alns_s"] += time.monotonic() - start
        return winner is not None
