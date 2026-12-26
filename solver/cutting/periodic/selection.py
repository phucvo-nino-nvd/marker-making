"""Select integer repetitions, charging a seam once per distinct band."""

import itertools
import time

import highspy
import numpy as np

from .assembly import cuts, sequence


def optimize(counts, periods, upper, demand, loose, seams, deadline, start=None):
    """C.T @ n + left = demand. Activate a seam y for each band with n <= U y.

    The relaxation distributes the seam cost over U possible repetitions.
    Only repetitions and activations need integrality, since left is then integral.
    """
    integer = start is not None
    k, types = counts.shape
    extra = k if integer else 0
    model = highspy.Highs()
    model.setOptionValue("output_flag", False)
    model.setOptionValue("threads", 1)
    model.addRows(
        types + extra,
        np.r_[demand, np.full(extra, -highspy.kHighsInf)],
        np.r_[demand, np.zeros(extra)],
        0,
        [],
        [],
        [],
    )
    row, col = np.nonzero(counts)
    columns = np.r_[row, k + np.arange(types)]
    rows = np.r_[col, np.arange(types)]
    vals = np.r_[counts[row, col], np.ones(types)]
    costs = np.r_[periods if integer else periods + seams / upper, loose]
    bounds = np.r_[upper, demand]
    if integer:
        bands = np.arange(k)
        columns = np.r_[columns, bands, k + types + bands]
        rows = np.r_[rows, types + bands, types + bands]
        vals = np.r_[vals, np.ones(k), -upper]
        costs = np.r_[costs, seams]
        bounds = np.r_[bounds, np.ones(k)]
    order = np.argsort(columns, kind="stable")
    starts = np.searchsorted(columns[order], np.arange(len(costs)))
    model.addCols(
        len(costs), costs, np.zeros(len(costs)), bounds, len(rows), starts, rows[order], vals[order]
    )
    if integer:
        model.changeColsIntegrality(
            2 * k, np.r_[bands, k + types + bands], np.ones(2 * k, np.uint8)
        )
        model.setOptionValue("mip_rel_gap", 2e-4)
        initial = highspy.HighsSolution()
        initial.col_value = np.r_[start, demand - start @ counts, start > 0].tolist()
        model.setSolution(initial)
    left = deadline - time.monotonic()
    if left <= 0:
        return None
    model.setOptionValue("time_limit", left)
    if model.run() == highspy.HighsStatus.kError:
        return None
    sol = model.getSolution()
    if not sol.value_valid or (not integer and not sol.dual_valid):
        return None
    copies = np.asarray(sol.col_value[:k])
    prices = np.asarray(sol.row_dual[:types])
    if not np.isfinite(copies).all() or not np.isfinite(prices).all():
        return None
    return copies, prices


def repetitions(counts, demand):
    return np.min(np.where(counts, demand // np.maximum(counts, 1), demand.max()), axis=-1)


def choose(o, previous, deadline, stop, *, uniform=False):
    """Always re-optimize the full order, even after pricing only its residual."""
    o.need = o.full.copy()
    if not o.columns or not o.full.any():
        return {}
    keys = list(o.columns)
    counts = np.asarray(keys)
    upper = repetitions(counts, o.full)
    eligible = np.flatnonzero(upper > 0)
    if not len(eligible):
        return {}
    keys = [keys[i] for i in eligible]
    counts, upper = counts[eligible], upper[eligible]
    periods = np.array([o.columns[key][1] for key in keys])
    start = np.array([previous.get(key, 0) for key in keys])

    def finish(n):
        left = o.full - n @ counts
        if (left < 0).any() or (n < 0).any():
            raise ValueError("Số lượng chi tiết trong dải vượt đơn hàng.")
        o.need = left
        return {keys[i]: int(n[i]) for i in np.flatnonzero(n)}

    def relax(loose, seam):
        return optimize(counts, periods, upper, o.full, loose, seam, deadline)

    if not start.any():
        lp = relax(1.5 * o.flat, 60.0)
        if lp is not None:
            fractional = lp[0]
            left = o.full.copy()
            for i in np.argsort(-fractional * periods):
                start[i] = max(0, min(int(fractional[i] + 1e-6), repetitions(counts[i], left)))
                left -= start[i] * counts[i]
        if not start.any():
            # A fully fractional optimum has no whole copies to estimate the seam from.
            i = np.argmax((counts @ o.flat) / periods)
            start[i] = upper[i]
    if stop() or time.monotonic() >= deadline:
        return finish(start)

    basis = np.flatnonzero(start)
    density = float((start @ counts) @ o.flat / (start @ periods))
    if density <= 0.042:
        return finish(start)
    blocks = [(*o.columns[keys[i]], start[i]) for i in basis]
    now = time.monotonic()
    seq = sequence(o, blocks, now + min(6.0, (deadline - now) * 0.25), stop)
    seam = 60.0
    if seq:
        losses = [-seq[0][3].min(), seq[-1][4].max()]
        for a, b in itertools.pairwise(seq):
            gap = (a[4] - b[3]).max()
            losses.append(gap if np.isfinite(gap) else 0.0)
        seam = max(0.0, float(np.mean(losses)))

    lp = relax(1.3 * o.flat / density, seam)
    if lp is None or stop():
        return finish(start)
    # Charge harder parts more. Small residual rings typically pack less densely.
    loose = np.clip(lp[1] * density, 0.95 * o.flat, 1.25 * o.flat) / (density - 0.042)
    lp = relax(loose, seam)
    if lp is None:
        return finish(start)
    reduced = (periods + seam / upper - counts @ lp[1]) / periods
    ix = np.union1d(np.argsort(reduced)[:500], basis)
    # Distribute the measured seam cost by the cheapest cut through each band.
    seams = np.full(len(ix), seam)
    if not uniform:
        ragged = np.array([max(0.0, cuts(o, *o.columns[keys[i]])[0].min()) for i in ix])
        reference = ragged[start[ix] > 0].mean()
        if reference > 1e-8:
            seams *= np.clip(ragged / reference, 0.3, 2.5)
    if not stop():
        solution = optimize(
            counts[ix], periods[ix], upper[ix], o.full, loose, seams, deadline, start[ix]
        )
        if solution is not None:
            n = np.rint(solution[0]).astype(int)
            if (n >= 0).all() and (n @ counts[ix] <= o.full).all():
                start[ix] = n
    return finish(start)
