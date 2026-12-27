"""Independent D5 period selector for a dedicated geometry lane.

One instance per order and thread. The caller passes copies of the measured
lengths and of the incumbent plan. No CPU worker, GPU, file I/O or LP here.
"""
from __future__ import annotations
from collections import Counter
from types import SimpleNamespace
import math
import random
import time

from . import master
from ._d5_opening import Opening
from .bands import Periods


class ColumnSource:
    def __init__(self,order,seed):
        self.stats=Counter()
        self.order=order
        self.seed=int(seed)
        self.target=order.demand
        self.start=time.monotonic()
        self.until=self.start
        self.busy=False
        self.enabled=order.rotation=="free" and order.max_sets>=3
        self.units=[tuple(int(j==i) for j in range(4)) for i,n in enumerate(self.target) if n]
        self.base=order.ideal(self.target)
        self.price_scale=1.
        self.time_estimate=.026
        self.turn=0
        self.worker=SimpleNamespace(seed=self.seed,order=order,stop=self.expired,
             elapsed=lambda:time.monotonic()-self.start,
             left=lambda:max(0.,self.until-time.monotonic()))
        self.p=SimpleNamespace(order=order,target=order.demand,stats=self.stats,items={},
              s=self.worker,units=self.units,rng=random.Random(self.seed^0xf04fb),
              lengths={},shadow=SimpleNamespace(cost={}),prices=None,warm=(),
              focus=SimpleNamespace(price=self.price))
        self.policy=Opening(self.p)

    def expired(self):
        return time.monotonic()>=self.until

    def price(self,m):
        if self.p.prices is not None:
            return sum(q*x for q,x in zip(self.p.prices,m))
        return self.price_scale*self.order.ideal(m)

    def feedback(self,m,rec,L):
        """Observe a Polisher record and the marker length before its LP.

        The same lane should consume this after dequeueing a completed LP
        record. Checked lengths remain exclusively owned by the main solver.
        """
        if not self.enabled or not rec or self.busy:return
        m=tuple(m)
        if len(m)!=4 or not any(m) or min(m)<0 or not math.isfinite(L) or L<=0:return
        if sum(n*c for n,c in zip(m,self.order.counts))>640:return
        if m not in self.p.items:self.p.items[m]=self.order.items(m)
        self.policy.feedback(m,rec,L)
        if len(self.p.items)>32:
            self.p.items={k:v for k,v in self.p.items.items() if k in self.policy.bank}

    def offer(self,m):
        return (m is not None and m not in self.p.lengths and m not in self.p.shadow.cost
                and self.policy.tried[m]==0 and self.order.fits_bounds(m) and
                master.max_layers(m,self.target)>0 and
                8<=sum(x*n for x,n in zip(m,self.order.counts))<=590)

    def fallback(self):
        """Sample untried baseline periods, even before the initial plan."""
        q=self.policy
        if q.templates is None:q.templates=list(q.candidates())
        if not q.templates:return None
        rng=self.p.rng
        count=len(q.templates)
        start=rng.randrange(count)
        options=[]
        for i in range(count):
            m=q.templates[(start+i)%count]
            if not self.offer(m):continue
            ideal=self.order.ideal(m)
            gap=max(.02,min(.42,(self.price(m)-ideal)/ideal))
            value=rng.uniform(.5,1.45)*gap*ideal*master.max_layers(m,self.target)
            options.append((value,m))
            if len(options)>=32:break
        return max(options)[1] if options else None

    def next_mix(self,lengths,warm,prices=None,*,raw=None,seconds=.15):
        """Return an unmeasured four-integer mix or None.

        seconds is an advisory pricing slice. A NumPy batch can cross its
        boundary. Check the order's actual remaining time before Native.
        """
        if not self.enabled or not seconds>.001 or self.busy:return None
        start=time.monotonic()
        self.busy=True
        self.until=start+seconds
        try:
            p=self.p
            q=self.policy
            if q.menus and any(lengths.get(m,math.inf)>L+1.e-6 for m,L in p.lengths.items()):
                q.menus.clear()
                q.queue.clear()
                q.pending.clear()
                q.index=None
                self.stats["d5_resets"]+=1
            p.lengths=dict(lengths)
            p.warm=tuple(warm or ())
            if p.warm and any(m not in p.lengths for m,h in p.warm):
                p.warm=()
            p.prices=tuple(prices) if prices is not None and len(prices)==4 else None
            p.shadow.cost=dict(raw) if raw else {}
            self.price_scale=master.cost(p.warm,p.lengths)/self.base if p.warm else 1.16
            can_price=(p.warm and all(m in p.lengths for m in self.units) and
                       self.worker.left()>=min(.1,1.25*self.time_estimate))
            self.turn+=1
            if can_price and not q.queue and not q.pending and self.turn%5:
                before=time.monotonic()
                if q.launches<4 and not q.disabled:
                    q.pending.extend(q.pair())
                if not q.pending and not q.skip and not self.expired():
                    q.schedule()
                spent=time.monotonic()-before
                self.time_estimate=.70*self.time_estimate+.30*spent
                self.stats["d5_pricing_s"]+=spent
            chosen=None
            kind=None
            for key,queue in (("twin",q.pending),("payoff",q.queue)):
                while queue:
                    m,h=queue.popleft()
                    if self.offer(m):
                        chosen=m
                        kind=key
                        break
                if chosen:break
            if chosen is None:
                chosen=self.fallback()
                kind="fallback"
            if chosen is not None:
                q.tried[chosen]+=1
                self.stats["d5_"+kind]+=1
            else:
                self.stats["d5_empty"]+=1
            return chosen
        finally:
            self.busy=False
            self.stats["d5_calls"]+=1
            self.stats["d5_wall_s"]+=time.monotonic()-start
