"""Reweight existing 4C marker choices without scheduling any extra search."""
from bisect import bisect_right
from itertools import accumulate
from math import sqrt


def _pick(weights, quantile):
    # Same inverse CDF as Random.choices(..., k=1). Share the draw with
    # the control so the counter describes this decision on this state.
    cumulative = list(accumulate(weights))
    return bisect_right(cumulative, quantile * cumulative[-1], 0, len(weights) - 1)


class _Yield:
    """Recent rate of checked length saved, with a prior for unseen markers."""
    def __init__(self, seconds, fraction):
        self.cost = seconds
        self.gain = fraction
        self.dry = 0.

    def observe(self, seconds, fraction, improved):
        self.cost = .7 * self.cost + .3 * seconds
        self.gain = .7 * self.gain + .3 * fraction
        self.dry = 0. if improved else self.dry + seconds

    def factor(self, seconds, fraction):
        # Saturate windfalls from early construction. Slowly return to
        # exploration as big historical wins are followed by dry seconds.
        rate = self.gain / max(.25 * seconds, self.cost)
        relative = min(4., rate * seconds / fraction)
        return sqrt((.5 + relative) / (1. + min(3., self.dry / (4. * seconds))))


class Region:
    def __init__(self, planner):
        self.p = planner
        self.native = {}
        self.duet = {}
        self.snapshot = {}
        self.pending = None

    def track(self, mix, before, now, seconds):
        # A first construction has no checked reference to improve on.
        picked, self.pending = self.pending, None
        if before is None or now is None:
            return
        gain = max(0., before - now)
        state = self.native.setdefault(mix, _Yield(.15, .001))
        state.observe(seconds, min(.004, gain / before), gain >= .01)
        if picked is not None and mix == picked[0]:
            stats = self.p.stats
            stats["region_focus_trials"] += 1
            stats["region_focus_s"] += seconds
            stats["region_focus_improved"] += int(gain > 0.)
            stats["region_focus_layer_mm"] += gain * picked[1]

    def active(self, weights):
        p = self.p
        adjusted = []
        for mix, layers in p.warm:
            state = self.native.setdefault(mix, _Yield(.15, .001))
            adjusted.append((p.lengths[mix] * layers)**.91 * state.factor(.15, .001))
        q = p.rng.random()
        index = _pick(adjusted, q)
        self.pending = p.warm[index]
        p.stats["region_focus_picks"] += 1
        p.stats["region_focus_changed"] += int(index != _pick(weights, q))
        return self.pending[0]

    def candidate(self, options, duet):
        p = self.p

        def priority(option):
            score, mix, layers = option
            state = self.duet.setdefault(mix, _Yield(12., .003))
            # Only read completed Duet rounds. A deferred pick pays nothing.
            spent, gain = duet.spent[mix], duet.gain[mix]
            old_s, old_gain = self.snapshot.get(mix, (0., 0.))
            if spent > old_s:
                change = max(0., gain - old_gain)
                state.observe(spent - old_s, min(.012, change), change * p.lengths[mix] >= .01)
                self.snapshot[mix] = spent, gain
            return score * state.factor(12., .003), mix, layers

        pick = max(options, key=priority)[1:]
        p.stats["region_duet_picks"] += 1
        p.stats["region_duet_changed"] += int(pick != max(options)[1:])
        return pick
