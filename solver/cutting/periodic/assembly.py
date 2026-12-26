"""Cut periodic strips into finite blocks and minimize fabric lost at the joins."""

import itertools
import math
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import shapely
from shapely.geometry import Polygon

from ..checker import _too_deep
from .pricing import native


def conflicts(o, new, near):
    """Check only pairs involving a moved piece, using the checker's penetration tolerance."""
    polys = np.array([Polygon(drawn(o, *r)) for r in new + near], dtype=object)
    a, b = shapely.STRtree(polys).query(polys[: len(new)])
    unique = a < b
    a, b = a[unique], b[unique]
    hit = shapely.relate_pattern(polys[a], polys[b], "T********")
    for i, j in zip(a[hit], b[hit]):
        if _too_deep(polys[i], polys[j]):
            yield i, j


def verified_blocks(o, picked):
    """Check the selected periods on full outlines, including the wraparound seam.

    A relaxed native proposal can have a contact beyond the checker tolerance.
    Send the smaller offending piece in every copy back to the residual packer.
    """
    blocks = []
    for key, n in picked.items():
        pieces, period = o.columns[key]
        adjacent = [(t, x + period, y, a) for t, x, y, a in pieces]
        remove = set()
        for i, j in conflicts(o, pieces, adjacent):
            j %= len(pieces)
            if i not in remove and j not in remove:
                remove.add(min((i, j), key=lambda k: o.flat[pieces[k][0]]))
        if remove:
            for i in remove:
                o.need[pieces[i][0]] += n
            pieces = [p for i, p in enumerate(pieces) if i not in remove]
        if pieces:
            blocks.append((pieces, period, n))
    return blocks


def split(o, chunks):
    """Balance each piece count first, then the total area of each batch."""
    base, extra = np.divmod(o.need, chunks)
    counts = np.tile(base, (chunks, 1))
    loads = counts @ o.flat
    for t in np.argsort(-o.flat):
        take = np.argsort(loads)[: extra[t]]
        counts[take, t] += 1
        loads[take] += o.flat[t]
    return counts


def leftovers(o, workers, deadline, stop):
    if not o.need.any():
        return []
    chunks = max(1, round(o.need.sum() / 200))
    counts = split(o, chunks)
    trials = max(2, workers // chunks)
    seconds = (deadline - time.monotonic()) / math.ceil(trials * chunks / workers)

    def nest(job):
        k, attempt, seed = job
        if stop() or time.monotonic() >= deadline:
            return None
        types = np.repeat(np.arange(o.T), counts[k]).tolist()
        request = {
            "W": o.W,
            "seconds": seconds,
            "threads": 1,
            "seed": seed,
            "shapes": o.poly,
            "items": [(t, -1) for t in types],
            "initial": None,
        }
        # A plain strip is a valid period too, even if ring search fails.
        rows = native(request, "--ring" if attempt else "", deadline)
        if not rows or len(rows[-1]["poses"]) != len(types):
            return None
        row = rows[-1]
        period = row.get("period", row.get("length_mm"))
        if not period or period <= 0:
            return None
        pieces = [
            (t, x, max(0.0, min(y, o.W - o.h[t])), int(a))
            for t, (x, y, a) in zip(types, row["poses"])
        ]
        return pieces, period, 1

    jobs = [(k, s, o.rng.getrandbits(40)) for s in range(trials) for k in range(chunks)]
    best = [None] * chunks
    with ThreadPoolExecutor(workers) as executor:
        for (k, _, _), block in zip(jobs, executor.map(nest, jobs)):
            if block and (not best[k] or block[1] < best[k][1]):
                best[k] = block
    return best if all(best) else None


def turned(o, pieces):
    return [(t, -x - o.w[t], max(0.0, o.W - y - o.h[t]), 180 - a) for t, x, y, a in pieces]


def drawn(o, t, x, y, a):
    v = o.poly[t] if a == 0 else -o.poly[t]
    return v - v.min(0) + (x, y)


def contour(vertices, cells, step):
    """Enclose every edge segment inside each horizontal slice, including its endpoints."""
    lo, hi = np.full(cells, np.inf), np.full(cells, -np.inf)
    for (x0, y0), (x1, y1) in zip(vertices, np.roll(vertices, -1, 0)):
        if y0 > y1:
            x0, y0, x1, y1 = x1, y1, x0, y0
        if y1 == y0:
            continue
        a, b = max(0, int(y0 / step)), min(cells, math.ceil(y1 / step))
        if b <= a:
            continue
        y = np.arange(a, b + 1) * step
        y[0], y[-1] = y0, y1
        x = x0 + (y - y0) * ((x1 - x0) / (y1 - y0))
        np.minimum(lo[a:b], np.minimum(x[:-1], x[1:]), out=lo[a:b])
        np.maximum(hi[a:b], np.maximum(x[:-1], x[1:]), out=hi[a:b])
    return lo, hi


def cuts(o, pieces, period):
    """Rank cyclic cuts by the excess length of a block over its nominal period."""
    left = np.array([x for _, x, _, _ in pieces])
    right = left + [o.w[t] for t, *_ in pieces]
    order = np.argsort(left + right)
    left, right = left[order], right[order]
    # At cut k move the first k pieces into the following period.
    lo = np.minimum(
        np.minimum.accumulate(left[::-1])[::-1],
        np.r_[np.inf, np.minimum.accumulate(left[:-1]) + period],
    )
    hi = np.maximum(
        np.maximum.accumulate(right[::-1])[::-1],
        np.r_[-np.inf, np.maximum.accumulate(right[:-1]) + period],
    )
    return hi - lo - period, order


def phases(o, pieces, period, keep):
    step = max(1.5, o.W / 1500)
    cells = math.ceil(o.W / step)
    spans, order = cuts(o, pieces, period)
    lo, hi = map(np.array, zip(*(contour(drawn(o, *p), cells, step) for p in pieces)))
    rank = np.argsort(order)
    for k in np.argsort(spans)[:keep]:
        late = rank < k
        offset = late[:, None] * period
        yield late, (lo + offset).min(0), (hi + offset).max(0) - period


def sequence(o, blocks, deadline, stop):
    """Anneal the order, cut and orientation of blocks using pooled contours."""
    states, choices = [], []
    # Bound the quadratic pair-cost table and the working set for contours.
    limit = min(99, max(1, 1000 // len(blocks)))
    for b, (pieces, period, _) in enumerate(blocks):
        begin = len(states)
        for flip, poses in enumerate((pieces, turned(o, pieces))):
            if stop() or time.monotonic() >= deadline:
                return None
            for phase in phases(o, poses, period, limit):
                states.append((b, flip, *phase))
        choices.append(np.arange(begin, len(states)))

    left = np.array([s[3] for s in states], np.float32)
    right = np.array([s[4] for s in states], np.float32)
    first, last = -left.min(1), right.max(1)
    # Separate blocks with no common occupied slice need no extra fabric.
    bins = np.arange(0, left.shape[1], 5)
    lo = np.minimum.reduceat(left, bins, axis=1)
    hi = np.maximum.reduceat(right, bins, axis=1)
    costs = np.empty((len(states), len(states)), np.float32)
    for i in range(len(states)):
        if i % 32 == 0 and (stop() or time.monotonic() >= deadline):
            return None
        costs[i] = (hi[i] - lo).max(1)
    costs[~np.isfinite(costs)] = 0

    def cost(seq):
        return float(first[seq[0]] + last[seq[-1]]) + sum(
            float(costs[a, b]) for a, b in itertools.pairwise(seq)
        )

    rng = o.rng
    noise = np.random.default_rng(rng.getrandbits(63))
    seq = [rng.choice(indices) for indices in choices]
    rng.shuffle(seq)
    current = best = cost(seq)
    saved = seq[:]
    start = time.monotonic()
    while (now := time.monotonic()) < deadline and not stop():
        temperature = 60 * ((deadline - now) / (deadline - start)) ** 2 + 0.05
        for _ in range(100):
            trial = seq[:]
            i, j = rng.randrange(len(seq)), rng.randrange(len(seq))
            z = rng.random()
            if z < 0.85:
                if z >= 0.55:
                    trial.insert(i, trial.pop(j))
                options = choices[states[trial[i]][0]]
                loss = (first[options] if i == 0 else costs[trial[i - 1], options]) + (
                    last[options] if i + 1 == len(seq) else costs[options, trial[i + 1]]
                )
                if z < 0.55:
                    loss = loss - temperature * noise.gumbel(size=len(loss))
                trial[i] = options[np.argmin(loss)]
            else:
                i, j = sorted((i, j))
                trial[i : j + 1] = reversed(trial[i : j + 1])
            value = cost(trial)
            if value < current or rng.random() < math.exp((current - value) / temperature):
                seq, current = trial, value
            if current < best:
                saved, best = seq[:], current
    return [states[i] for i in saved]


def layout(o, blocks, sequence):
    """Track the whole occupied frontier so nonadjacent thin blocks cannot collide."""
    front = np.zeros(len(sequence[0][3]))
    rows, spots = [], []
    for b, flip, late, left, right in sequence:
        pieces, period, n = blocks[b]
        poses = turned(o, pieces) if flip else pieces
        at = float((front - left).max())
        spots.append(at)
        front = np.maximum(front, at + n * period + right)
        for k in range(n):
            rows.extend(
                (t, at + x + (k + int(after)) * period, y, a)
                for (t, x, y, a), after in zip(poses, late)
            )
    spots.append(float(front.max()))
    return rows, spots


def result(order, rows):
    """Reassign physical copies to complete sets and restore original vertex order."""
    by_type = defaultdict(list)
    for t, x, y, a in rows:
        by_type[t].append((float(x), float(y), int(a)))
    items = order.items(order.demand)
    poses = [by_type[it.shape].pop() for it in items]
    if any(by_type.values()):
        raise ValueError("Dư chi tiết khi ghép dải.")
    return {
        "markers": [{"marker_id": 1, "spreads": [1]}],
        "placements": order.placements(1, items, poses),
    }
