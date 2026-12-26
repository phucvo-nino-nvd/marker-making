"""Race Compact and one adaptive repair on the same checked marker."""
from collections import Counter
import time
from types import SimpleNamespace

from .alns import ALNS
from .compact4 import Compact


class Duo:
    def __init__(self, planner):
        self.p = planner
        self.compact = Compact(planner)
        # Reuse ALNS's selection and feedback without charging standalone ALNS
        # counters for operators that ran as part of Duo.
        self.repair = ALNS(SimpleNamespace(s=planner.s, stats=Counter()))

    def step(self, search, seconds):
        p = self.p
        s, stats = p.s, p.stats
        start = time.monotonic()
        end = start + min(seconds, s.left() - p._tail())
        if (len(s.accepted) < 3 or s.stop() or len(search.workers) < 2
                or search.pool is None or p._near_limit()):
            return False
        pick = self.compact.candidate()
        if not pick:
            if any(2 <= len(p.items[m]) <= 256 for m, _ in p.warm):
                stats["duo_exhausted"] += 1
            else:
                stats["duo_skipped"] += 1
            return False
        mix, layers, count = pick
        items, initial = p.items[mix], p.cols[mix].poses
        before = p.lengths[mix]
        # Match Compact's wall allowance and single-check reserve. The
        # background worker receives only what remains when it actually starts.
        check = max(.012, 1.25 * stats["marker_check_ema_s"])
        emit = max(.015, min(.10, stats["plan_emit_max_s"]))
        until = end - check - emit
        if until - time.monotonic() < .02:
            stats["duo_deferred"] += 1
            return False

        def run(worker, seed, style, levels):
            stamp = time.monotonic()
            if stamp >= until:
                return None, None
            poses = worker.search(items, seed, style, levels, until - stamp, initial)
            return poses, time.monotonic() - stamp

        self.compact.tried[mix] = before, count + 1
        stats["duo_calls"] += 1
        op = self.repair._pair()[0]
        # Preserve Compact's stand-alone seed stream. Style 17 draws from
        # a separate stream in the upper half of the native uint64 range.
        seed18 = self.compact.rng.getrandbits(63)
        seed17 = (1 << 63) | self.repair.rng.getrandbits(63)
        task = search.pool.submit(run, search.workers[1], seed17, 17, op + 1)
        try:
            primary = run(search.workers[0], seed18, 18, 9)
        finally:
            secondary = task.result()

        trials = []
        for name, (poses, elapsed) in (("compact", primary), ("alns", secondary)):
            if elapsed is None:
                stats["duo_" + name + "_late"] += 1
                continue
            stats["duo_" + name + "_trials"] += 1
            stats["duo_" + name + "_s"] += elapsed
            if poses and len(poses) == len(items):
                length = search.length(items, poses)
                if length < before - 1e-7:
                    stats["duo_" + name + "_shorter"] += 1
                    trials.append((length, name, poses))

        trials.sort(key=lambda trial: trial[0])
        if len(trials) == 2:
            stats["duo_both"] += 1
            if trials[0][0] == trials[1][0]:
                if stats["duo_ties"] % 2:
                    trials.reverse()
                stats["duo_ties"] += 1

        winner = None
        for rank, (_, name, poses) in enumerate(trials):
            # The second check is opportunistic. Reprice it if the first
            # rejection was expensive, preserving both the slice and the tail.
            need = max(check, 1.25 * stats["marker_check_ema_s"])
            if (s.stop() or end - time.monotonic() < need
                    or p._near_limit(max(p._tail(), 1.25 * stats["marker_check_max_s"]))):
                stats["duo_clipped"] += 1
                break
            if rank:
                stats["duo_fallback"] += 1
            if not p.update(mix, poses):
                stats["duo_rejected"] += 1
                stats["duo_" + name + "_rejected"] += 1
                continue
            winner = name
            p.best_unconstrained[mix] = p.lengths[mix], poses
            p.stall[mix] = 0
            stats["duo_improved"] += 1
            stats["duo_won_" + name] += 1
            delta = before - p.lengths[mix]
            stats["duo_layer_mm"] += layers * delta
            if 0 < delta < .01:
                stats["duo_tiny"] += 1
            if (not s.stop() and end - time.monotonic() >= .75 * emit
                    and not p._near_limit(p._tail())):
                prior = s.accepted[0][2]["score"]["length_mm"]
                p.refresh()
                saved = prior - s.accepted[0][2]["score"]["length_mm"]
                stats["duo_saved_mm"] += saved
                stats["duo_" + name + "_saved_mm"] += saved
            else:
                stats["duo_pending"] += 1
            break

        if secondary[1] is not None:
            selected = self.repair.operators[op]
            stats["duo_op_" + selected] += 1
            if winner == "alns":
                stats["duo_won_" + selected] += 1
            self.repair._record((op,), op if winner == "alns" else None,
                                (before - p.lengths[mix]) / before)
        stats["duo_s"] += time.monotonic() - start
        return winner is not None
