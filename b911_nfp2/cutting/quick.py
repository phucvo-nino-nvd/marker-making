"""Deterministic first placements and fallback without native libraries."""
from __future__ import annotations

import random


def pack(order, items, variant=0, seed=223):
    """Left-fill using the free segments along the width of the current strip.

    A conservative envelope is enough to guarantee an early complete marker.
    Skip occupied space up to locked boxes, whose polygons can interlock.
    """
    shapes, W = order.shapes, order.width
    rng = random.Random(seed)
    heights = [(0., W, 0.)]
    poses = [it.lock for it in items]
    ids = [i for i, it in enumerate(items) if it.lock is None]
    a = [shapes[it.shape] for it in items]

    def occupy(low, high, end):
        nonlocal heights
        new = []
        for lo, hi, x in heights:
            if hi <= low or lo >= high or x >= end:
                new.append((lo, hi, x))
                continue
            if lo < low:
                new.append((lo, low, x))
            if new and new[-1][2] == end and abs(new[-1][1] - max(low, lo)) < 1e-10:
                new[-1] = new[-1][0], min(hi, high), end
            else:
                new.append((max(lo, low), min(hi, high), end))
            if hi > high:
                new.append((high, hi, x))
        heights = new

    for i, pose in enumerate(poses):
        if pose:
            x, y, _ = pose
            occupy(y, y+a[i].height, x+a[i].width)
    if variant == 0:
        ids.sort(key=lambda i: (-a[i].width, -a[i].height))
    elif variant == 1:
        ids.sort(key=lambda i: (-a[i].height*a[i].width, -a[i].width))
    elif variant == 2:
        ids.sort(key=lambda i: (-a[i].height, -a[i].width))
    else:
        ids.sort(key=lambda i: -a[i].area*rng.uniform(0.4, 1.6))
    orientation = {}
    for i in ids:
        p, it = a[i], items[i]
        best = None
        for j, (y, _, x) in enumerate(heights):
            if y + p.height > W + 1e-8:
                break
            cost = 0.
            for k in range(j, len(heights)):
                lo, hi, right = heights[k]
                if lo >= y + p.height - 1e-10:
                    break
                x = max(x, right)
                cost += (min(y+p.height, hi) - lo)*right
            value = (x - 0.12*cost/p.height, x, y)
            if best is None or value < best:
                best = value
        if best is None:
            raise ValueError("Có chi tiết vượt khổ vải.")
        _, x, y = best
        angle = it.angle
        if angle == -1:
            if order.rotation == "set":
                angle = orientation.setdefault(it.set_id, 180*((it.set_id+variant+1) % 2))
            else:
                angle = 180*((i+variant) % 2)
        poses[i] = (x, y, angle)
        occupy(y, y+p.height, x+p.width)
    return poses
