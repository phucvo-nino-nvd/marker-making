"""Allocate CPU time using progress of the best checked cutting plan."""
from __future__ import annotations

import math
from collections import Counter


class Schedule:
    def __init__(self, session):
        self.s = session
        self.solved = -1
        self.stamp = None
        self.credit = Counter()
        self.exposure = Counter()
        self.protected_until = None

    def sample(self, lane):
        # The checker already sums marker length times actual layers, even
        # when a master solve changes every mix. Ignore unselected layouts.
        now = self.s.elapsed()
        length = self.s.accepted[0][2]["score"]["length_mm"]
        if self.stamp is not None:
            dt = max(0., now - self.stamp)
            saved = max(0., self.length - length)
            # Four seconds of active work per lane. Freeze the other lane's
            # history while it is idle. Weight by time, not by batch count.
            decay = math.exp(-dt / 4.)
            self.credit[lane] = decay * self.credit[lane] + saved
            self.exposure[lane] = decay * self.exposure[lane] + 4. * (1. - decay)
            self.s.stats["sched_" + lane + "_s"] += dt
            self.s.stats["sched_" + lane + "_saved_mm"] += saved
        self.stamp, self.length = now, length

    def rate(self, lane):
        return self.credit[lane] / max(.1, self.exposure[lane])

    def begin(self, duration):
        self.sample("focus")
        # Preserve a long uninterrupted search for topology changes. Require
        # sustained evidence, not a single dry batch, to switch back to Focus.
        self.protected_until = self.stamp + max(5., .65 * duration)
        self.last_competitive = self.stamp
        self.s.stats["sched_rounds"] += 1

    def yield_to_focus(self):
        if self.protected_until is None:
            return False
        self.sample("duet")
        if self.rate("duet") >= .6 * self.rate("focus") or self.exposure["focus"] < 1.:
            self.last_competitive = self.stamp
        if self.stamp < self.protected_until or self.stamp - self.last_competitive < 1.25:
            return False
        self.s.stats["sched_switches"] += 1
        return True

    def finish(self):
        self.sample("duet")
        self.protected_until = None
        # Retain a minimum three-second Focus interval between rounds, but
        # return sooner to a productive lane on longer orders.
        return .45 if self.rate("duet") > self.rate("focus") else .88
