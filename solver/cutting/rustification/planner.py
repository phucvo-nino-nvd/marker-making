"""Recombine checked layouts across Rustification search stages."""
from collections import Counter
import math

from .. import master
from ..model import SIZES
from ..planner import BasePlanner, Layout
from ..solver import Session
from .cooperate import Duet


class Planner(BasePlanner):
    def __init__(self, session, *, cooperative=True):
        super().__init__(session)
        if cooperative:
            self.duet = Duet(self)

    def collect(self, candidates):
        """Keep the shortest checked layout for each size mix across runs."""
        for candidate in candidates:
            layers = Counter()
            for marker in candidate["score"]["markers"]:
                mix = tuple(marker["mix"][size] for size in SIZES)
                layers[mix] += marker["layers"]
                length = marker["length_mm"]
                if length < self.lengths.get(mix, math.inf):
                    rows = [row for row in candidate["result"]["placements"]
                            if row["marker_id"] == marker["marker_id"]]
                    self.cols[mix] = Layout(mix, [], rows, length)
                    self.lengths[mix] = length
            self.plan_set.add(tuple(sorted(layers.items())))

    def combine(self):
        plans = [p for p in self.plan_set if all(m in self.cols for m, _ in p)]
        if not plans:
            return
        best = min(plans, key=lambda p: master.cost(p, self.lengths))
        improved, _ = master.optimize(self.target, self.lengths, min(1.5, self.s.left()), best)
        if improved:
            plans.append(improved)
        for plan in sorted(set(plans), key=lambda p: (master.cost(p, self.lengths), len(p), p))[:3]:
            self.emit(plan, "Phối lại sơ đồ")


def plan(session):
    from . import periodic
    if periodic.eligible(session):
        periodic.run(session, Planner)
        return
    # B3 alone for short jobs. Longer orders also get an independent B2
    # search, followed by the same integer recombination as the pooled run.
    if session.duration <= 600:
        Planner(session).run()
        return
    pool = Planner(session)
    pool.plan_set.clear()
    for cooperative in (True, False):
        budget = min(600, session.left()) if cooperative else session.left() - 1.5
        if budget <= 0 or session.stop():
            break
        stage = Session(dict(session.req, seconds=budget), stop=session.stop)
        checkpoints = iter((10, 30, 60, 120, 300, 600, 900, 1200, 1800, 2700, 3600))
        checkpoint = next(checkpoints)
        previous = []

        def record(response):
            nonlocal checkpoint, previous
            elapsed = stage.elapsed()
            if elapsed > checkpoint:
                pool.collect(previous)
                while elapsed > checkpoint:
                    checkpoint = next(checkpoints, math.inf)
            candidates = response["candidates"]
            for _, key, row in stage.accepted:
                if not any(row["result"] is c["result"] for c in previous):
                    session.accept(row["name"], row["result"], key)
            previous = candidates

        stage.publish = record
        Planner(stage, cooperative=cooperative).run()
        pool.collect(previous)
        session.stats.update(stage.stats)
        session.failures.update(stage.failures)
    if not session.stop():
        pool.combine()
