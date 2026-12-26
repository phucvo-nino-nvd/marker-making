"""Generate repeatable layouts priced by the remaining demand for each piece."""

import hashlib
import math
import os
import random
import subprocess
import time
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import highspy
import numpy as np
import orjson

from ..model import from_placement
from ..strip import BINARY


def native(request, flag, deadline):
    """Keep each strip process inside the inherited CPU allocation and time budget."""
    seconds = min(request["seconds"], deadline - time.monotonic() - 0.1)
    if seconds <= 0.02:
        return []
    try:
        run = subprocess.run(
            [BINARY, *([flag] if flag else [])],
            input=orjson.dumps(dict(request, seconds=seconds), option=orjson.OPT_SERIALIZE_NUMPY)
            + b"\n",
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=dict(
                os.environ,
                RAYON_NUM_THREADS="1",
                CUDA_VISIBLE_DEVICES="",
                PRICE_STRICT="1",
                PRICE_ITERS="2",
            ),
            timeout=seconds + 0.1,
        )
        data = run.stdout
    except subprocess.TimeoutExpired as expired:
        data = expired.stdout or b""
    except OSError:
        return []
    # A killed worker may leave a partial final line.
    return [orjson.loads(line) for line in data.split(b"\n")[:-1] if line]


class Pool:
    """A column holds the piece counts, period in mm and poses for one repetition."""

    def __init__(self, order, candidates, seed):
        self.rng = random.Random(seed)
        self.W = order.width
        self.signature = hashlib.sha256(
            orjson.dumps(
                [
                    order.width,
                    order.demand,
                    [(p.size, p.pid, p.quantity, p.points) for p in order.shapes],
                ]
            )
        ).hexdigest()
        self.poly = [np.asarray(shape.points, dtype=float) for shape in order.shapes]
        self.T = len(self.poly)
        self.w = np.array([s.width for s in order.shapes])
        self.h = np.array([s.height for s in order.shapes])
        self.flat = np.array([s.area / self.W for s in order.shapes])
        self.full = np.array([order.inp["order"].get(s.size, 0) * s.quantity for s in order.shapes])
        ids = {}
        self.kin = [ids.setdefault(s.pid, len(ids)) for s in order.shapes]
        self.need = self.full.copy()
        self.windows = []
        self.columns = {}
        self.tried = {}
        self.bands = set()
        self.generated = 0
        seen = set()
        for candidate in candidates:
            groups = defaultdict(list)
            for row in candidate["result"]["placements"]:
                t = order.lookup[row["size"], row["piece_id"]]
                groups[row["marker_id"]].append((t, *from_placement(order.shapes[t], row)))
            for pieces in groups.values():
                length = max(x + self.w[t] for t, x, y, a in pieces)
                # Large single-ply seed plans provide windows only. A contour per
                # piece per phase would otherwise exceed the worker memory budget.
                if len(pieces) <= 512:
                    counts = self.add(pieces, length)
                else:
                    counts = tuple(np.bincount([p[0] for p in pieces], minlength=self.T))
                key = (counts, round(length, 3))
                if len(pieces) < 5 or key in seen:
                    continue
                seen.add(key)
                pieces.sort(key=lambda p: p[1] + self.w[p[0]] / 2)
                positions = np.array([x + self.w[t] / 2 for t, x, y, a in pieces])
                self.windows.append((positions, np.array([p[0] for p in pieces]), pieces, length))
        self.loose = None

    def add(self, pieces, period):
        counts = tuple(np.bincount([p[0] for p in pieces], minlength=self.T))
        if counts not in self.columns or period < self.columns[counts][1]:
            self.columns[counts] = (pieces, float(period))
        return counts

    def load(self, path):
        """Read offline proposals. Legacy JSONL has no signature, so check all its fields."""
        with path.open("rb") as stream:
            for line_no, line in enumerate(stream, 1):
                try:
                    band = orjson.loads(line)
                    period, poses = band["period"], band["pieces"]
                    if band.get("order", self.signature) != self.signature:
                        raise ValueError("wrong order")
                    if type(period) not in (float, int) or not 0 < period < 1e12:
                        raise ValueError("invalid period")
                    if not isinstance(poses, list) or not 1 <= len(poses) <= 256:
                        raise ValueError("invalid piece count")
                    for t, x, y, a in poses:
                        if not (
                            type(t) is int
                            and 0 <= t < self.T
                            and type(a) is int
                            and a in (0, 180)
                            and type(x) in (int, float)
                            and type(y) in (int, float)
                            and -0.01 <= x <= period + 0.01
                            and -0.01 <= y <= self.W - self.h[t] + 0.01
                        ):
                            raise ValueError("invalid pose")
                except (ValueError, KeyError, TypeError) as exc:
                    raise ValueError(
                        f"{path.name}, dòng {line_no}: dải không hợp lệ ({exc})"
                    ) from exc
                self.bands.add(self.add(poses, period))

    def save(self, path):
        """Save the shortest proposal per inventory, without modifying a prior archive."""
        with path.open("xb") as stream:
            for key, (pieces, period) in self.columns.items():
                if key in self.bands:
                    stream.write(
                        orjson.dumps(
                            {"order": self.signature, "period": period, "pieces": pieces},
                            option=orjson.OPT_SERIALIZE_NUMPY | orjson.OPT_APPEND_NEWLINE,
                        )
                    )

    def prices(self, deadline):
        """Cover demand by a fractional number of bands. Estimate seam costs later."""
        keep = np.flatnonzero(self.need)
        d = self.need[keep].astype(float)
        area = self.flat[keep]
        matrix = np.asarray(list(self.columns), dtype=float).reshape(-1, self.T)[:, keep]
        periods = np.array([p for _, p in self.columns.values()])
        if self.loose is None:
            self.loose = 1.1 * min(periods / np.maximum(matrix @ area, 1e-9), default=1.2)
        # The option to pack a single piece later bounds the shadow prices.
        counts = np.vstack((matrix, np.eye(len(keep))))
        costs = np.r_[periods, self.loose * area]
        col, row = np.nonzero(counts)
        starts = np.searchsorted(col, np.arange(len(costs)))

        def solve(interior):
            lp = highspy.Highs()
            lp.setOptionValue("output_flag", False)
            lp.setOptionValue("threads", 1)
            lp.setOptionValue("time_limit", max(0.001, deadline - time.monotonic()))
            if interior:
                lp.setOptionValue("solver", "ipm")
                lp.setOptionValue("run_crossover", "off")
            lp.addRows(len(d), d, np.full(len(d), highspy.kHighsInf), 0, [], [], [])
            lp.addCols(
                len(costs),
                costs,
                np.zeros(len(costs)),
                np.full(len(costs), highspy.kHighsInf),
                len(row),
                starts,
                row,
                counts[col, row],
            )
            if lp.run() == highspy.HighsStatus.kError:
                return None
            sol = lp.getSolution()
            if not sol.dual_valid or not sol.value_valid:
                return None
            return lp.getObjectiveValue(), np.maximum(0.0, sol.row_dual)

        solved = solve(False)
        if solved is None:
            return False
        value, dual = solved
        # Avoid chasing a single extreme vertex of a degenerate dual face.
        center = solve(True)
        if center is not None and abs(center[1] @ d - value) < 0.02 * value:
            dual = center[1]
        self.reduced = (periods - matrix @ dual) / periods
        self.values = np.zeros(self.T)
        weight = 0.85 if self.generated > 100 else 0.6
        reference = area * value / (d @ area)
        self.values[keep] = np.maximum(weight * dual + (1 - weight) * reference, 0.6 * reference)
        return True

    def window(self):
        """Pick a dense, valuable window of a checked marker for the next ring."""
        if not self.windows:
            return None
        best = None
        for _ in range(60):
            q = self.rng.randrange(len(self.windows))
            x, types, pieces, length = self.windows[q]
            prefix = np.r_[0.0, np.cumsum(self.values[types])]
            for factor in (self.rng.uniform(0.9, 1.3), self.rng.uniform(1.3, 2.6)):
                width = factor * self.w.max()
                starts = np.arange(0, max(1.0, length - width), max(60.0, length / 1000))
                i, j = np.searchsorted(x, starts), np.searchsorted(x, starts + width)
                scores = (prefix[j] - prefix[i]) / width
                scores *= (j - i >= 5) & (j - i <= 64)
                index = int(np.argmax(scores))
                key = (q, int(starts[index] // 200), int(width // 300))
                if (
                    scores[index] > 0
                    and (best is None or scores[index] > best[0])
                    and key not in self.tried
                ):
                    best = (scores[index], q, i[index], j[index], width, key)
        if best is None:
            return None
        _, q, i, j, width, key = best
        self.tried[key] = 1
        centers, _, pieces, _ = self.windows[q]
        poses = pieces[i:j]
        period = max(
            sum(self.flat[p[0]] for p in poses) / 0.80, max(self.w[p[0]] for p in poses) * 1.01
        )
        return [(t, (x - centers[i] + 1.0) * period / width, y, a) for t, x, y, a in poses], period

    def proposal(self, seconds):
        n = len(self.bands)
        trial = None
        if not n or self.rng.random() >= (0.85 if n > 800 else 0.6 if n > 25 else 0.25):
            trial = self.window()
        if trial is None:
            # Re-price a near-basis layout, occasionally doubling its period.
            if not n:
                return None
            columns = list(self.columns.values())
            indices = [i for i, key in enumerate(self.columns) if key in self.bands]
            idx = min(
                indices,
                key=lambda i: (
                    self.reduced[i] + self.rng.uniform(0, 0.008) + 0.004 * self.tried.get(i, 0)
                ),
            )
            self.tried[idx] = self.tried.get(idx, 0) + 1
            pieces, period = columns[idx]
            if self.rng.random() < 0.25 and len(pieces) <= 26:
                pieces = pieces + [(t, x + period, y, a) for t, x, y, a in pieces]
                period *= 2
            trial = pieces, period * 1.0005
        pieces, period = trial
        if not 2 <= len(pieces) <= 256:
            return None
        cap = np.minimum(self.need, np.where(self.flat > 0.02 * self.flat.max(), 24, 40))
        cap = np.maximum(cap, np.bincount([p[0] for p in pieces], minlength=self.T))
        return {
            "W": self.W,
            "seconds": seconds,
            "seed": self.rng.getrandbits(40),
            "shapes": self.poly,
            "kin": self.kin,
            "value": np.maximum(self.values, 1e-3 * self.flat),
            "cap": cap,
            "start": pieces,
            "period": period,
            "max_items": max(40, int(len(pieces) * 1.35)),
            "hot": self.rng.choice([0.001, 0.003, 0.006]),
        }

    def generate(self, workers, deadline, stop):
        """Serialize updates to the LP. Only independent native searches run in parallel."""
        self.tried.clear()
        if not (self.windows or self.bands) or not self.need.any() or not self.prices(deadline):
            return
        seconds = min(15.0, max(3.0, (deadline - time.monotonic()) / 4))
        pending = set()
        with ThreadPoolExecutor(workers) as executor:
            while not stop():
                left = deadline - time.monotonic()
                if left > 2.5 and len(pending) < workers:
                    request = self.proposal(min(left - 0.15, seconds))
                    if request:
                        pending.add(executor.submit(native, request, "--price", deadline))
                        continue
                if not pending:
                    return
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    for band in future.result():
                        poses, period = band["pieces"], band["period"]
                        if poses and math.isfinite(period) and period > 0:
                            self.bands.add(self.add(poses, period))
                            self.generated += 1
                if deadline - time.monotonic() > 2.5 and not self.prices(deadline):
                    return
