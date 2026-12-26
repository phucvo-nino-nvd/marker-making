"""Joint cutting-plan and strip-packing search."""
from __future__ import annotations

import math
import os
import random
import time
from .focus import Focus
from .cooperate import Duet
from collections import Counter
from dataclasses import dataclass

from . import master, transfer
from .model import Mix, SIZES, by_size
from .quick import pack
from .explore import Portfolio
from .schedule import Schedule
from .solver import Session, simple_marker, unit_mixes


@dataclass
class Layout:
    mix: Mix
    poses: list
    rows: list
    length: float


class Planner:
    def __init__(self, session, *, cooperative=True):
        self.s = session
        self.schedule = Schedule(session) if getattr(session, "profile_schedule", False) is True else None
        self.focus=Focus(self)
        self.duet = Duet(self) if cooperative else None
        self.order = session.order
        self.target = self.order.demand
        self.units = unit_mixes(self.target)
        self.cols = {}
        self.lengths = {}
        self.items = {}
        self.plan_set = {master.complete_with_units(self.target, [])}
        self.warm = ()
        self.prices = None
        self.pricing = None
        self.rng = random.Random(session.seed)
        self.touched = set()
        self.cap = self.order.limits.get("max_layers")
        self.stats = session.stats
        self.attempts = Counter()
        self.stall = Counter()
        self.lower = {}
        self.best_unconstrained = {}
        self.research = None
        if getattr(session, "search4", None):
            from .search4 import Controller
            self.research = Controller(self, session.search4)
        self.layout4d = None
        if getattr(session, "search4", None) == "finish" and os.getenv("IU_D_LAYOUT") == "1":
            from .layout4d import Join
            self.layout4d = Join(self)

    def _near_limit(self, floor=.18):
        """Avoid starting another synchronous validation after securing a triple."""
        if getattr(self.s, "profile_duet", False) is not True or len(self.s.accepted)<3:
            return False
        cost = max(self.stats["duet_accept_max_s"], self.stats["plan_emit_max_s"])
        return self.s.stop() or self.s.left() <= max(floor, min(2.,1.2*cost))

    def _tail(self):
        tail = max(.20, min(.60, self.stats["marker_check_ema_s"] + .12))
        if self.schedule is None:
            return tail
        # Keep time for a last master solve (80 ms), one checked publication
        # and the normal near-limit guard. The session owns the exit reserve.
        cost = max(self.stats["duet_accept_max_s"], self.stats["plan_emit_max_s"])
        return max(tail, .30, .12 + min(2., 1.25 * cost))

    def emit(self, signature, name, variant=0, alt=None):
        # For a regular plan, splitting preserves the layer count. master.cost
        # uses the same fsum(checked_length * layers) as Checker. All feasible
        # plans fill one fixed order on one fabric width, so a plan at least as
        # long as the last incumbent cannot beat it, even with a different key.
        if (getattr(self.s, "profile_check", False) is True and alt is None and not variant
                and len(self.s.accepted) == self.s.limit
                and master.cost(signature, self.lengths) >= self.s.accepted[-1][2]["score"]["length_mm"]):
            self.stats["check_prefilter_skips"] += 1
            return False
        rows, markers = [], []
        for mid, (mix, layers) in enumerate(signature, 1):
            layout = alt if alt and alt.mix == mix else self.cols[mix]
            rows.extend(dict(row, marker_id=mid) for row in layout.rows)
            spreads = master.split(layers, self.cap, variant)
            markers.append(dict(marker_id=mid, spreads=spreads))
        result = dict(markers=markers, placements=rows)
        key = (signature, tuple(tuple(m["spreads"]) for m in markers),
               (alt.mix,tuple(alt.poses)) if alt else None)
        return self.s.accept(name, result, key)

    def refresh(self, integer=False):
        if self._near_limit():
            self.stats["plan_refresh_clipped"] += 1
            return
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
                if self._near_limit():
                    self.stats["plan_refresh_clipped"] += 1
                    return
                bounded = getattr(self.s,"profile_duet",False) is True
                if bounded:
                    stamp = time.monotonic()
                self.emit(p, "Phối cỡ" if any(sum(m) > 1 for m, _ in p) else "Tách cỡ")
                if bounded:
                    self.stats["plan_emit_max_s"] = max(self.stats["plan_emit_max_s"],time.monotonic()-stamp)
        self.touched.clear()
        if self.schedule is not None and integer:
            self.schedule.solved = self.stats["improved"]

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
            # Under a one-set, one-layer restriction, the only remaining
            # production choice may be which selvage to cut along. Keep the
            # uncut width contiguous on either edge or divide it equally.
            lo=min(y for x,y,a in old.poses)
            hi=max(y+self.order.shapes[it.shape].height
                   for it,(x,y,a) in zip(items,old.poses))
            slack=self.order.width-(hi-lo)
            if slack>1.e-6:
                for name,amount in (("Sát biên dưới",0.),("Sát biên trên",slack),
                                    ("Căn giữa khổ",slack*.5)):
                    dy=amount-lo
                    if abs(dy)<1.e-7:
                        continue
                    poses=[(x,y+dy,a) for x,y,a in old.poses]
                    alt=Layout(mix,poses,self.order.placements(1,items,poses),old.length)
                    self.emit(self.warm,name,alt=alt)
                    if len(self.s.accepted)>=3:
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
        bounded = getattr(self.s, "profile_duet", False) is True
        measured = bounded or getattr(self.s, "profile_check", False) is True
        if bounded:
            # One expensive marker can consume the rest of an order. Check
            # at the shared entry to geometry, transfer, focus and Duet.
            if self._near_limit(max(.20, 1.25*self.stats["marker_check_max_s"])):
                self.stats["marker_clipped"] += 1
                return False
        if measured:
            start = time.monotonic()
        trial = simple_marker(mix, self.order, items, poses)
        score = self.s.checker.check(trial, rotation=self.order.rotation, limits=self.order.limits,
                                     mix=by_size(mix))
        if measured:
            dt=time.monotonic()-start
            self.stats["marker_check_max_s"] = max(self.stats["marker_check_max_s"],dt)
            self.stats["marker_check_ema_s"] = .75*(self.stats["marker_check_ema_s"] or dt)+.25*dt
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
            if self.pricing:
                for h,b,g in self.pricing.complements.get(mix,()):
                    if b in self.cols:
                        self.plan_set.add(tuple(sorted(((mix,h),(b,g)))))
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
                self.best_unconstrained[mix]=self.lengths[mix],poses
                self.refresh()

    def transfer_from(self, search, mix, items, attempt):
        # Retain direct construction as a control. A donor is a verified
        # marker, and can be regraded or repeated before f64 reconciliation.
        if not search.workers or self.s.left()<.04 or sum(mix)<2:
            return
        if attempt and (self.stall[mix]<4 or attempt%12!=7):
            return
        donor=transfer.nearest_donor(self.order,mix,self.lengths)
        if donor is None:
            return
        src,copies=donor
        changed=sum(abs(a-copies*b) for a,b in zip(mix,src))//2
        if not attempt and (copies>1 or changed>1):
            return
        if attempt and self.lengths.get(mix) and (
              self.order.ideal(src)/self.lengths[src] < self.order.ideal(mix)/self.lengths[mix]-.012):
            return
        start=transfer.substitute(self.order,src,self.cols[src].poses,items,self.rng,
            copies=copies,alternating=bool(copies>1 and self.order.rotation!="fixed" and self.rng.randrange(2)))
        if start is None:
            return
        self.stats["regrade_calls"]+=1
        trial=search.workers[0].search(items,self.rng.getrandbits(63),11,5,min(.14,self.s.left()),start)
        if trial is not None and self.update(mix,trial):
            self.best_unconstrained[mix]=self.lengths[mix],trial
            self.stall[mix]=0
            self.stats["regrade_gain"]+=1
            self.refresh()

    def geometry(self, search, mix):
        if mix not in self.items:
            self.items[mix] = self.order.items(mix)
        items = self.items[mix]
        attempt = self.attempts[mix]
        self.attempts[mix] += 1
        prior = self.best_unconstrained.get(mix)
        seconds = None
        if getattr(self.s, "profile_duet", False) is True and len(self.s.accepted)>=3:
            # The two workers still need to finish when the generator closes.
            # Leave the tail of the slice for validation and publication.
            seconds = self.s.left()-self._tail()
            if seconds <= .002:
                self.attempts[mix] -= 1
                return
        stream = search.batch(items,attempt,prior[1] if prior else None,seconds=seconds,stall=self.stall[mix],
                              active=any(m==mix for m,h in self.warm))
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
        if not self._near_limit(.34 if self.schedule is None else self._tail()+.14):
            self.transfer_from(search,mix,items,attempt)

    def select(self):
        # Price saved material in mm summed over all layers. A plateau reduces
        # priority, but a later improvement can restore it immediately.
        if not self.warm:
            return self.rng.choice([m for m in self.units if m not in self.cols] or self.units)
        active = list(self.warm)
        if self.pricing and self.rng.random()<.083 and self.s.left()>.08:
            proposal=self.pricing.offer(self)
            if proposal:
                self.stats["new_columns"]+=1
                return proposal
        if self.rng.random() < .2:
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
        if self.s.left()>.15 and self.order.max_sets>1:
            from .pricing import Pricing
            self.pricing=Pricing(self.order)
            for p in self.pricing.pairs:
                self.plan_set.add(p)
            primary=self.pricing.prime()
            mixes=list(dict.fromkeys(mixes[:6]+primary+mixes[6:]))
        initial = self.units + mixes
        since_ip = 0
        last_solve = 0.
        with Portfolio(self.s) as search:
            k = 0
            while self.s.left()>.004 and not self.s.stop() and not self._near_limit(self._tail()+.04):
                if self.layout4d and self.layout4d.advance(search):
                    continue
                if self.research and self.research.closing(search):
                    continue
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
                    before = self.stats["improved"]
                    if self.duet:
                        self.duet.advance(search)
                        if self.s.left()<.015 or self.s.stop() or self._near_limit():
                            break
                    if self.schedule is not None and self._near_limit(self._tail()+.16):
                        break
                    mix = self.research.select() if self.research else None
                    if mix is None:
                        mix = self.focus.select(search)
                    if self._near_limit(self._tail()+.01):
                        break
                    since_ip += self.stats["improved"]-before
                before = self.stats["improved"]
                start=time.monotonic()
                original=self.lengths.get(mix)
                self.geometry(search,mix)
                self.focus.track(mix,original,time.monotonic()-start)
                if self.research:
                    self.research.after(search, mix)
                since_ip += self.stats["improved"]-before
                if since_ip and (since_ip>=6 or self.s.elapsed()-last_solve>.35):
                    self.refresh(integer=True)
                    since_ip = 0
                    last_solve = self.s.elapsed()
                k += 1
                if k==len(self.units)+2 and self.warm:
                    self.alternatives()
                if k==len(initial):
                    self.refresh(integer=True)
                    self.alternatives()
                if k>=len(initial) and self.warm and len(self.s.accepted)==3:
                    if master.cost(self.warm,self.lengths)<=self.order.ideal(self.target)+1e-7:
                        break
        self._finish()

    def _finish(self):
        scheduled = self.schedule is not None and len(self.s.accepted) >= 3
        if scheduled:
            if self.schedule.stamp is not None:
                self.schedule.sample("focus")
            if self.schedule.solved == self.stats["improved"] and not self.touched:
                self.stats["sched_final_current"] += 1
                return
        if self._near_limit():
            self.stats["plan_final_clipped"] += 1
            if scheduled:
                self.stats["sched_final_pending"] += 1
            return
        if scheduled:
            before = self.s.accepted[0][2]["score"]["length_mm"]
        self.refresh(integer=True)
        self.alternatives()
        if scheduled:
            pending = self.touched or self.schedule.solved != self.stats["improved"]
            self.stats["sched_final_pending" if pending else "sched_final_refresh"] += 1
            self.stats["sched_final_saved_mm"] += max(0., before - self.s.accepted[0][2]["score"]["length_mm"])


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
        stage_req = dict(session.req, seconds=budget)
        # Splitting a long order must not re-enable the short-order clock.
        stage_req.pop("profile_duet", None)
        stage_req.pop("profile_schedule", None)
        stage_req.pop("profile_overlap", None)
        stage = Session(stage_req, stop=session.stop)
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
