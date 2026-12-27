"""Restricted cutting-stock master, using lengths from actual placements.

    min sum(L[m] * h[m])    A @ h == order, h non-negative integer.

One column is a complete marker. Unlimited spreads make the *total* number
of plies h independent of the per-spread cap, even when only one ply fits.
"""
from __future__ import annotations

import math
from .model import Mix

Plan = tuple[tuple[Mix, int], ...]


def split(layers: int, cap: int | None, variant=0):
    """Prefer few spreads. Expose other real spreading choices for small orders."""
    limit = min(cap or layers, layers)
    n, r = divmod(layers, limit)
    full = [limit]*n + ([r] if r else [])
    if not variant:
        return full
    for k in range(len(full)):
        if full[k] > 1:
            size = full[k]
            if variant == 1:
                return sorted(full[:k]+[size-1, 1]+full[k+1:], reverse=True)
            if size > 3:
                return sorted(full[:k]+[size//2, size-size//2]+full[k+1:], reverse=True)
            if size > 2:
                return sorted(full[:k]+[1]*size+full[k+1:], reverse=True)
            if k+1 < len(full) and full[k+1] > 1:
                return sorted(full[:k]+[1,1,1,full[k+1]-1]+full[k+2:], reverse=True)
    return full


def products(plan: Plan):
    return tuple(sum(m[i]*h for m, h in plan) for i in range(4))


def max_layers(mix: Mix, order: Mix):
    return min(d//n for d, n in zip(order, mix) if n)


def cost(plan: Plan, lengths):
    return math.fsum(lengths[mix]*h for mix, h in plan)


def residual(order, mix, h):
    return tuple(d - n*h for d, n in zip(order, mix))


def complete_with_units(order, fragments):
    counts = {}
    for m, h in fragments:
        if h > 0:
            order = residual(order, m, h)
            counts[m] = counts.get(m, 0)+h
    if min(order) < 0:
        return ()
    for i, n in enumerate(order):
        if n:
            e = tuple(int(i == j) for j in range(4))
            counts[e] = counts.get(e, 0)+n
    return tuple(sorted(counts.items()))


def optimize(order, lengths, seconds, warm=()):
    from .reduced import hybrid
    return hybrid(order,lengths,seconds,warm)


def _highs(order, lengths, seconds, warm=()):
    """Solve LP for prices, then the integer master with a verified warm start.

    The LP bound applies to this finite set of columns only. A timeout may
    still supply an incumbent. Recheck the integer equations before use.
    """
    import highspy
    import numpy as np

    mixes = list(lengths)
    n = len(mixes)
    if seconds <= 0 or n == 0:
        return (), None
    model = highspy.Highs()
    model.setOptionValue("output_flag", False)
    model.setOptionValue("threads", 1)
    model.setOptionValue("parallel", "off")
    model.setOptionValue("mip_rel_gap", 0.)
    model.setOptionValue("time_limit", float(seconds))
    A = np.asarray(mixes, dtype=np.float64)
    cols, rows = np.nonzero(A)
    starts = np.searchsorted(cols, np.arange(n))
    model.addRows(4, order, order, 0, [], [], [])
    model.addCols(n, [lengths[m] for m in mixes], np.zeros(n), np.full(n, highspy.kHighsInf),
                  len(rows), starts, rows, A[cols, rows])
    model.run()
    lp = model.getSolution()
    prices = tuple(lp.row_dual) if lp.dual_valid else None

    def to_plan(raw):
        if not raw.value_valid:
            return ()
        plan = tuple(sorted((m, round(h)) for m, h in zip(mixes, raw.col_value) if round(h) > 0))
        if products(plan) == order:
            return plan
        return ()

    first = to_plan(lp)
    if first or seconds <= model.getRunTime():
        return first, prices
    model.changeColsIntegrality(n, np.arange(n), np.ones(n, dtype=np.uint8))
    if warm:
        incumbent = dict(warm)
        model.setSolution(n, np.arange(n), [incumbent.get(m, 0) for m in mixes])
    model.run()
    return to_plan(model.getSolution()), prices


def proposed_mixes(order, max_size, rng):
    """Interleave demand proportions, nested tiers, pure and complementary mixes."""
    target = order.demand
    sizes = [i for i, d in enumerate(target) if d]
    tiers = [tuple(int(n >= h) for n in target) for h in sorted(set(target)-{0})]
    units = [tuple(int(j == i) for j in range(4)) for i in sizes]
    total = sum(target)
    max_size = min(max_size, total, order.max_sets)
    ratios, groups, fills = [], [], []
    for k in range(2, int(max_size)+1):
        count = [k*d//total for d in target]
        for i in sorted(sizes, key=lambda i: -(k*target[i] % total))[:k-sum(count)]:
            count[i] += 1
        m = tuple(count)
        ratios.append(m)
        left = residual(target, m, max_layers(m, target))
        if sum(left):
            h = max(1, math.ceil(sum(left)/max_size))
            fills.append(tuple(round(n/h) for n in left))
        for t in tiers + units:
            if k % sum(t) == 0:
                groups.append(tuple(n * (k//sum(t)) for n in t))
    rng.shuffle(groups)
    rng.shuffle(fills)
    candidates = tiers[:1] + ratios[:5] + tiers[1:] + ratios[5:] + fills + groups
    return [m for m in dict.fromkeys(candidates) if 1 < sum(m) <= max_size
            and order.fits_bounds(m) and max_layers(m, target) > 0]
