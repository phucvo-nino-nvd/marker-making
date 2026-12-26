"""Join two checked markers and let the existing CPU lanes close the seam."""
from collections import Counter, defaultdict, deque
from itertools import combinations_with_replacement
import math
import random
import time


def exchange(plan, left, right):
    """Combine equal plies only. Unmatched plies retain their old layout."""
    counts = Counter(dict(plan))
    h = counts[left] // 2 if left == right else min(counts[left], counts[right])
    mix = tuple(a + b for a, b in zip(left, right))
    counts[left] -= h
    counts[right] -= h
    counts[mix] += h
    return mix, h, tuple(sorted((m, n) for m, n in counts.items() if n))


def assemble(p, items, left, right, turn):
    """Order.items groups sets by size. Preserve the copy order within each set."""
    slots = defaultdict(deque)
    for mix, offset, flip in ((left, 0., False), (right, p.lengths[left] + 1e-6, turn)):
        for item, (x, y, a) in zip(p.items[mix], p.cols[mix].poses):
            if flip:
                shape = p.order.shapes[item.shape]
                x = max(0., p.lengths[mix] - x - shape.width)
                y = max(0., p.order.width - y - shape.height)
                a = 180 - a
            slots[item.shape].append((x + offset, y, a))
    return [slots[it.shape].popleft() for it in items]


class Join:
    def __init__(self, planner):
        self.p = planner
        self.rng = random.Random(planner.s.seed ^ 0x4D4A4F49)
        self.round = 0
        self.seen = set()
        planner.stats["layout4d_enabled"] += 1

    def pick(self, late):
        p = self.p
        choices = []
        for (a, _), (b, _) in combinations_with_replacement(p.warm, 2):
            # Keep the early exchange compatible with the 256-piece finisher.
            # Only allow larger markers after the main search has run.
            if not late and a == b:
                continue
            n = len(p.items[a]) + len(p.items[b])
            if n > (640 if late else 256):
                continue
            mix, h, plan = exchange(p.warm, a, b)
            if not h or not p.order.fits_bounds(mix):
                continue
            base = p.lengths[a] + p.lengths[b]
            if base > p.order.max_length or (a, b, base) in self.seen:
                continue
            # Do not propose a new column if an existing one already saves
            # more than an estimated seam. Rank by layers, not marker length.
            headroom = min(base - p.order.ideal(mix), .04 * p.order.width)
            gain = headroom - max(0., base - p.lengths.get(mix, math.inf))
            if gain > 1e-6:
                choices.append((h * gain, -n, a, b, mix, plan))
        return max(choices, default=None)

    def advance(self, search):
        p = self.p
        s, stats = p.s, p.stats
        if self.round >= 2 or not p.warm or len(s.accepted) < 3:
            return False
        late = s.left() <= 1.65 + p._tail()
        if not late and (self.round or s.elapsed() < .32 * s.duration):
            return False
        self.round = 2 if late else 1
        if s.stop() or len(search.workers) < 2 or search.pool is None:
            return False
        pick = self.pick(late)
        if not pick:
            stats["layout4d_no_pair"] += 1
            return False
        _, _, left, right, mix, plan = pick
        start = time.monotonic()
        base = p.lengths[left] + p.lengths[right]
        reserve = p._tail() + max(.10, 2.5 * stats["marker_check_max_s"]) + max(
            .10, 1.5 * stats["plan_emit_max_s"])
        until = start + min(.32, s.left() - reserve)
        if until - start < .04:
            stats["layout4d_clipped"] += 1
            return False
        items = p.order.items(mix)
        initial = assemble(p, items, left, right, False)
        flip = p.order.rotation != "fixed"
        other = (assemble(p, items, left, right, True) if flip
                 else assemble(p, items, right, left, False))
        self.seen.add((left, right, base))
        stats["layout4d_calls"] += 1
        stats["layout4d_double" if left == right else "layout4d_cross"] += 1
        seed = self.rng.getrandbits(62)

        def run(i, poses):
            seconds = until - time.monotonic()
            if seconds <= 0.:
                return None
            return search.workers[i].search(items, seed + i, 10 + i, 7, seconds, poses)

        task = search.pool.submit(run, 1, other)
        try:
            first = run(0, initial)
        finally:
            second = task.result()
        trials = []
        bound = min(base, p.lengths.get(mix, math.inf))
        for poses in (first, second):
            if poses and len(poses) == len(items):
                stats["layout4d_returned"] += 1
                if search.length(items, poses) < bound - 1e-7:
                    trials.append(poses)
        stats["layout4d_shorter"] += len(trials)
        for poses in sorted(trials, key=lambda t: search.length(items, t)):
            if s.stop() or s.left() <= reserve or p._near_limit(reserve):
                stats["layout4d_clipped"] += 1
                break
            p.items[mix] = items
            if not p.update(mix, poses):
                stats["layout4d_rejected"] += 1
                continue
            p.plan_set.add(plan)
            p.best_unconstrained[mix] = p.lengths[mix], poses
            p.stall[mix] = 0
            stats["layout4d_accepted"] += 1
            if not s.stop() and not p._near_limit(p._tail() + .05):
                prior = s.accepted[0][2]["score"]["length_mm"]
                p.refresh()
                stats["layout4d_saved_mm"] += max(0., prior - s.accepted[0][2]["score"]["length_mm"])
            break
        stats["layout4d_s"] += time.monotonic() - start
        return True
