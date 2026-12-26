"""Optional rival layouts and adaptive native moves for the finish profile."""
from __future__ import annotations

import math
import os
from collections import Counter, OrderedDict, deque
from dataclasses import dataclass


@dataclass
class Rival:
    poses: tuple
    length: float
    cells: Counter
    age: int


class Archive:
    """Private search seeds. Never publish a seed or install it as a column."""

    def __init__(self, k):
        self.k = k
        self.banks = OrderedDict()

    @staticmethod
    def cells(order, items, poses):
        # Count repeated pieces in the same 1/8-width square. Swapping two
        # identical copies does not make a new layout. Keep rotations distinct.
        scale = 8. / order.width
        return Counter((it.shape, int(x * scale), int(y * scale), a)
                       for it, (x, y, a) in zip(items, poses))

    def take(self, p, mix):
        bank = self.banks.get(mix)
        if not bank:
            return None
        self.banks.move_to_end(mix)
        # Prefer an untried start at similar quality. Pop before the call:
        # even an unchanged result costs one of its five attempts.
        best = p.lengths[mix]
        bank[:] = [r for r in bank if r.length < 1.065 * best]
        if not bank:
            return None
        rank = min(range(len(bank)), key=lambda i: bank[i].length / best + .006 * bank[i].age)
        p.stats["e_archive_reused"] += 1
        p.stats["e_archive_nonbest"] += int(bank[rank].length > min(r.length for r in bank))
        return bank.pop(rank)

    def collect(self, p, mix, previous, trials):
        """Called after geometry has consumed all proposals, before transfer."""
        items = p.items[mix]
        incumbent = p.cols[mix].poses
        best = p.lengths[mix]
        stats = p.stats
        reference = None
        if previous is not incumbent:
            trials.append((previous, 0, "previous"))
        for poses, age, source in trials:
            if not poses or poses is incumbent or len(items) != len(poses) or age >= 5:
                continue
            length = max(x + p.order.shapes[it.shape].width
                         for it, (x, y, _) in zip(items, poses))
            if not (best + 1e-6 < length < best * 1.065 and length <= p.order.max_length):
                continue
            if any(not (math.isfinite(x) and math.isfinite(y) and a in (0, 180))
                   for x, y, a in poses):
                continue
            if reference is None:
                reference = self.cells(p.order, items, incumbent)
            cells = self.cells(p.order, items, poses)
            bank = self.banks.setdefault(mix, [])
            self.banks.move_to_end(mix)
            if len(self.banks) > 8:
                self.banks.popitem(last=False)
                stats["e_archive_evictions"] += 1
            # Compare against the checked incumbent and the closest rival.
            overlap = sum((reference & cells).values())
            nearest, similar = max(((sum((r.cells & cells).values()), i)
                                    for i, r in enumerate(bank)), default=(0, -1))
            stats["e_archive_compared"] += 1
            stats["e_archive_overlap_sum"] += max(overlap, nearest) / len(items)
            if overlap >= .90 * len(items):
                stats["e_archive_near_incumbent"] += 1
                continue
            if nearest >= .90 * len(items):
                stats["e_archive_near_rival"] += 1
                if length >= bank[similar].length:
                    continue
                bank.pop(similar)
            elif len(bank) >= self.k:
                worst = max(range(len(bank)), key=lambda i: bank[i].length)
                if length >= bank[worst].length:
                    continue
                bank.pop(worst)
            bank.append(Rival(tuple(poses), length, cells, age))
            stats["e_archive_retained"] += 1
            stats["e_archive_from_" + source] += 1
            stats["e_archive_peak"] = max(stats["e_archive_peak"], len(bank))


class Adaptive:
    """Choose between the two existing native neighborhoods within a lane."""

    def __init__(self):
        self.recent = deque(maxlen=16)

    def choose(self, default, stats):
        # Preserve the ordinary cadence on a dry window. Force a probe
        # if one style has not been tried in the last seven decisions.
        gain, cost = Counter(), Counter()
        for style, mm, seconds in self.recent:
            gain[style] += mm
            cost[style] += seconds
        style = default
        last = [s for s, _, _ in self.recent][-7:]
        if len(last) == 7 and len(set(last)) == 1:
            style = 12 if last[0] == 14 else 14
            stats["e_adapt_probes"] += 1
        elif cost[12] and cost[14] and (gain[12] or gain[14]):
            other = 12 if default == 14 else 14
            style = max((default, other), key=lambda s: gain[s] / cost[s])
            stats["e_adapt_ranked"] += 1
        stats["e_adapt_calls"] += 1
        stats["e_adapt_changed"] += int(style != default)
        return style

    def record(self, p, mix, layers, before, poses, style, seconds, lane):
        # The planner retains the original object only after checking it.
        # In Duet a simultaneous, better strip proposal must get the credit.
        gain = 0.
        if poses and p.cols[mix].poses is poses:
            gain = max(0., before - p.lengths[mix]) * layers
        self.recent.append((style, gain, max(.001, seconds)))
        prefix = f"e_adapt_{lane}_{style}_"
        p.stats[prefix + "calls"] += 1
        p.stats[prefix + "s"] += seconds
        p.stats[prefix + "layer_mm"] += gain
        p.stats["e_adapt_productive"] += int(gain > 0.)
        p.stats["e_adapt_layer_mm"] += gain


class Strategy:
    def __init__(self, planner, k, adapt):
        self.p = planner
        self.archive = Archive(k) if k else None
        self.focus = Adaptive() if adapt else None
        self.duet = Adaptive() if adapt else None

    @classmethod
    def configured(cls, planner):
        if getattr(planner.s, "search4", None) != "finish":
            return None
        flag = os.getenv("IU_E_ARCHIVE")
        k = int(flag) if flag in ("1", "3", "5", "8") else 0
        adapt = os.getenv("IU_E_ADAPT") == "1"
        return cls(planner, k, adapt) if k or adapt else None

    def active(self, items):
        p = self.p
        if len(p.s.accepted) >= 3 and p.s.left() > .35:
            for mix, layers in p.warm:
                if p.items[mix] is items:
                    return mix, layers
        return None
