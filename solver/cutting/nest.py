"""Fixed-sheet nest search shared by the order benchmark and the web planner.

A lane searches for a target number of complete sets by varying the sheet
length. Only checked markers enter the integer layer-selection problem.
"""
from __future__ import annotations

from collections import Counter
import math
import os
from pathlib import Path
import warnings

import numpy as np
from scipy.optimize import LinearConstraint, milp

from checker import SIZES


def order_binary():
    default = Path(__file__).resolve().parents[1] / "target" / "release" / "nest"
    return Path(os.environ.get("IU_NEST_BIN") or default)


def lanes(checker):
    """Preserve the 16 mixes and their order from the 0 mm benchmark."""
    active = [s for s in SIZES if checker.order[s]]
    if len(active) == 4:
        jobs = [({s: 1}, n) for n in (1, 4, 7) for s in active]
        jobs.extend([({"S": 1, "M": 1}, 3), ({"L": 1, "XL": 1}, 3),
                     ({"S": 1, "XL": 1}, 4), ({"M": 1, "L": 1}, 4)])
        return jobs
    targets = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 15, 18, 20, 21)
    return [({active[i % len(active)]: 1}, n) for i, n in enumerate(targets)]


class Lane:
    def __init__(self, data, checker, mix, target):
        self.mix, self.target = mix, target
        self.pieces = {str(j): p for j, p in enumerate(data["pieces"]) if p["size"] in mix}
        self.sheet = dict(W=data["W"], pieces=[dict(p, id=j) for j, p in self.pieces.items()])
        self.ideal = sum(checker.unit[s] for s in mix) / data["W"]
        self.high, self.low = .985, .4
        self.goal = .55 if target == 1 else (.805 if target <= 4 else .835)
        self.trial = 0

    def problem(self):
        self.trial += 1
        return dict(self.sheet, L=self.target * self.ideal / self.goal)

    def seconds(self):
        if self.trial <= 2:
            return 6 if self.target == 1 else 13
        return 14 if self.target == 1 else 23

    def command(self, binary, inp, out, seconds, seed):
        return [str(binary), str(inp), str(out), "--threads", "1", "--seed", str(seed),
                "--blocks", "1", "--rot-step", "180", "--time-limit", str(seconds)]

    def convert(self, original):
        # A sheet set can contain several sizes. Finals uses a new set ID per
        # (sheet set, size), and the original piece IDs (including integer IDs).
        ids, rows = {}, []
        for r in original:
            piece = self.pieces[str(r["piece_id"])]
            size = piece["size"]
            sid = ids.setdefault((r["set_id"], size), len(ids) + 1)
            rows.append(dict(marker_id=1, piece_id=piece["id"], size=size,
                             set_id=sid, vertices=r["vertices"]))
        return Counter(size for _, size in ids), rows

    def advance(self, n, length):
        if n >= self.target:
            self.low = max(self.low, self.goal, min(.974, n * self.ideal / length))
            self.high = max(self.high, self.low + .004)
        else:
            self.high = min(self.high, self.goal)
        if self.high - self.low < .004:
            self.high = min(.99, self.low + .012)
        if n >= self.target or self.low > .4:
            self.goal = min(.986, self.low + min(.055, .5 * (self.high - self.low)))
        else:
            self.goal = max(.34, self.goal - .06)


def remember(pool, counts, length, rows, origin):
    key = tuple(counts[s] for s in SIZES)
    if length >= pool.get(key, (math.inf,))[0]:
        return False
    pool[key] = (length, rows, origin)
    return True


def combine(pool, demand, seconds=.6):
    """Minimise fabric length subject to exact quantities. Reject rounded mismatches."""
    if not pool:
        return None
    counts = np.array(list(pool)).T
    costs = np.array([p[0] for p in pool.values()])
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Unrecognized options detected.*threads")
        solution = milp(c=costs, integrality=1, constraints=LinearConstraint(counts, demand, demand),
                        options={"time_limit": seconds, "threads": 1, "mip_rel_gap": 0.0})
    if solution.x is None:
        return None
    layers = np.rint(solution.x).astype(int)
    if (layers < 0).any() or not np.array_equal(counts @ layers, demand):
        return None
    markers, placements, sources = [], [], []
    for (key, (length, rows, origin)), h in zip(pool.items(), layers):
        if h == 0:
            continue
        mid = len(markers) + 1
        markers.append(dict(marker_id=mid, spreads=[int(h)]))
        placements.extend(dict(r, marker_id=mid) for r in rows)
        sources.append(dict(marker_id=mid, source=origin, mix=key, layers=int(h), length=length))
    return dict(markers=markers, placements=placements), sources
