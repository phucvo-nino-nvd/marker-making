"""Joint cutting-plan and strip-packing search."""
from __future__ import annotations

import math
import random
from collections import Counter
from dataclasses import dataclass

from . import master
from .model import Mix, by_size
from .quick import pack
from .explore import Portfolio
from .solver import simple_marker, unit_mixes


@dataclass
class Layout:
    mix: Mix
    poses: list
    rows: list
    length: float


class Planner:
    def __init__(self, session):
        self.s = session
        self.order = session.order
        self.target = self.order.demand
        self.units = unit_mixes(self.target)
        self.cols = {}
        self.lengths = {}
        self.items = {}
        self.plan_set = {master.complete_with_units(self.target, [])}
        self.warm = ()
        self.prices = None
        self.rng = random.Random(session.seed)
        self.touched = set()
        self.cap = self.order.limits.get("max_layers")
        self.stats = session.stats
        self.attempts = Counter()
        self.stall = Counter()
        self.lower = {}
        self.best_unconstrained = {}

    def emit(self, signature, name, variant=0, alt=None):
        rows, markers = [], []
        for mid, (mix, layers) in enumerate(signature, 1):
            layout = alt if alt and alt.mix == mix else self.cols[mix]
            rows.extend(dict(row, marker_id=mid) for row in layout.rows)
            spreads = master.split(layers, self.cap, variant)
            markers.append(dict(marker_id=mid, spreads=spreads))
        result = dict(markers=markers, placements=rows)
        key = (signature, tuple(tuple(m["spreads"]) for m in markers), bool(alt))
        return self.s.accept(name, result, key)

    def refresh(self, integer=False):
        if any(u not in self.cols for u in self.units) and not integer:
            return
        if integer and self.s.left() > 0.02 and len(self.cols) > 1:
            plan, prices = master.optimize(self.target, self.lengths,
                                           min(0.08, 0.25*self.s.left()), self.warm)
            if prices:
                self.prices = prices
            if plan:
                self.plan_set.add(plan)
            self.stats["master"] += 1
        if not self.plan_set:
            return
        def rank(p):
            return master.cost(p, self.lengths), len(p), p

        ranking = sorted((p for p in self.plan_set if all(m in self.cols for m, h in p)),
                         key=rank)
        known = {key[0] for _, key, _ in self.s.accepted if not key[2]}
        if ranking:
            self.warm = ranking[0]
        if len(self.plan_set) > 256:
            self.plan_set = set(ranking[:80])
        for p in ranking[:3]:
            if p not in known or any(m in self.touched for m, h in p):
                self.emit(p, "Phối cỡ" if any(sum(m) > 1 for m, _ in p) else "Tách cỡ")
        self.touched.clear()

    def alternatives(self):
        if not self.warm or len(self.s.accepted) >= 3:
            return
        for variant in (1, 2):
            self.emit(self.warm, "Chia bàn trải", variant)
            if len(self.s.accepted) >= 3:
                return
        for mix, _ in self.warm:
            old = self.cols[mix]
            items = self.items[mix]
            # Change the traversal of the marker or its orientation where permitted.
            for v in (1, 2, 3, 4):
                poses = pack(self.order, items, v, self.s.seed+v)
                if poses == old.poses:
                    continue
                rows = self.order.placements(1, items, poses)
                alt = Layout(mix, poses, rows, 0.)
                self.emit(self.warm, "Cách giác khác", alt=alt)
                if len(self.s.accepted) >= 3:
                    return

    def update(self, mix, poses):
        items = self.items[mix]
        self.stats["layouts"] += 1
        length = max(x+self.order.shapes[it.shape].width for it, (x, y, _) in zip(items, poses))
        if length > self.order.max_length + 1e-8:
            self.stats["overlength"] += 1
            return False
        if length > self.lengths.get(mix, math.inf) - 1e-7:
            return False
        trial = simple_marker(mix, self.order, items, poses)
        score = self.s.checker.check(trial, rotation=self.order.rotation, limits=self.order.limits,
                                     mix=by_size(mix))
        if not score["valid"]:
            self.s.failures.update(score["errors"])
            self.stats["invalid"] += 1
            return False
        length = score["length_mm"]
        fresh = mix not in self.cols
        self.cols[mix] = Layout(mix, poses, trial["placements"], length)
        self.lengths[mix] = length
        self.touched.add(mix)
        self.stats["improved"] += 1
        if fresh and sum(mix) > 1:
            self.add_plans(mix)
        return True

    def add_plans(self, mix):
        h = master.max_layers(mix, self.target)
        if h:
            self.plan_set.add(master.complete_with_units(self.target, [(mix, h)]))
            rest = master.residual(self.target, mix, h)
            for other in list(self.cols)[:40]:
                if sum(other) <= 1:
                    continue
                n = master.max_layers(other, rest)
                if n:
                    self.plan_set.add(master.complete_with_units(self.target, [(mix, h), (other, n)]))

    def quick(self, mix, variants):
        if mix not in self.items:
            self.items[mix] = self.order.items(mix)
        for v in variants:
            poses = pack(self.order, self.items[mix], v, self.s.seed+v)
            if self.update(mix, poses):
                self.refresh()

    def geometry(self, search, mix):
        if mix not in self.items:
            self.items[mix] = self.order.items(mix)
        items = self.items[mix]
        attempt = self.attempts[mix]
        self.attempts[mix] += 1
        prior = self.best_unconstrained.get(mix)
        if attempt%7==3 and prior and search.workers:
            stream = (search.polish(items,prior[1]),)
        else:
            stream = search.batch(items,attempt,prior[1] if prior else None)
        self.stall[mix] += 1
        for poses in stream:
            if poses is None:
                continue
            length = max(x+self.order.shapes[it.shape].width
                         for it,(x,y,_) in zip(items,poses))
            if length >= self.best_unconstrained.get(mix,(math.inf,None))[0] - 1e-8:
                continue
            if length > self.order.max_length+1e-8 or self.update(mix,poses):
                self.best_unconstrained[mix] = length, poses
                self.stall[mix] = 0
                if length <= self.order.max_length+1e-8:
                    self.refresh()

    def select(self):
        # Price saved material in mm summed over all layers. A plateau reduces
        # priority, but a later improvement can restore it immediately.
        if not self.warm:
            return self.rng.choice([m for m in self.units if m not in self.cols] or self.units)
        active = list(self.warm)
        if self.rng.random() < .24:
            trial = self.rng.sample(list(self.cols),min(15,len(self.cols)))
            def priority(m):
                h = master.max_layers(m,self.target)
                value = sum(a*b for a,b in zip(self.prices,m)) if self.prices else self.lengths[m]
                potential = min(value - .93*self.lengths[m], .2*self.lengths[m])
                return h*max(.001,potential)/math.sqrt(1+self.attempts[m])
            return max(trial,key=priority)
        weights = [h*self.lengths[m]/math.sqrt(1+self.stall[m]) for m,h in active]
        return self.rng.choices([m for m,h in active], weights)[0]

    def run(self):
        for m in self.units:
            self.order.validate_mix(m)
            self.quick(m,[0])
        mixes = master.proposed_mixes(self.order,12,self.rng)
        initial = self.units + mixes
        since_ip = 0
        last_solve = 0.
        with Portfolio(self.s) as search:
            k = 0
            while self.s.left()>.004 and not self.s.stop():
                if k<len(self.units):
                    mix = self.units[k]
                elif not self.warm:
                    mix = self.select()
                    # A very tight cutting table may require several attempts
                    # even for a one-product marker.
                    if k%5==4 and mixes:
                        mix = self.rng.choice(mixes)
                elif k<len(initial):
                    mix = initial[k]
                else:
                    mix = self.select()
                before = self.stats["improved"]
                self.geometry(search,mix)
                since_ip += self.stats["improved"]-before
                if since_ip and (since_ip>=6 or self.s.elapsed()-last_solve>.35):
                    self.refresh(integer=True)
                    since_ip = 0
                    last_solve = self.s.elapsed()
                k += 1
                if k==len(initial):
                    self.refresh(integer=True)
                    self.alternatives()
                if k>=len(initial) and self.warm and len(self.s.accepted)==3:
                    if master.cost(self.warm,self.lengths)<=self.order.ideal(self.target)+1e-7:
                        break
        self.refresh(integer=True)
        self.alternatives()


def plan(session):
    Planner(session).run()
