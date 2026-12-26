"""Continuous, single-owner column construction.

Each upload is a copy of numerical features and verified prices. The independent
worker never sees the live master or any external layouts.
"""
from collections import Counter,deque
from threading import Event
from queue import SimpleQueue,Empty
from time import monotonic
import random
from .column_source import ColumnSource

class Stream:
    def __init__(self,order,seed,worker):
        self.order=order
        self.seed=seed
        self.w=worker
        self.stop=Event()
        self.publish=SimpleQueue()
        self.controls=SimpleQueue()
        self.telemetry=Counter()
        self.feedback=SimpleQueue()
        self.rng=random.Random(seed^0x182a29)
        self.until=0.
        self.fut=None
        self.last=0.

    def tick(self,relay):
        p=relay.p
        if self.fut and self.fut.done():
            self.fut.result()
            return
        if self.fut is None or p.s.elapsed()-self.last>.075:
            self.last=p.s.elapsed()
            self.controls.put((dict(p.lengths),tuple(p.warm),tuple(p.prices) if p.prices else None,dict(p.shadow.cost)))
        if self.fut is None:
            self.until=monotonic()+p.s.left()-.34
            self.fut=relay.pool.submit(self.cycle)
        while True:
            try:m,q=self.publish.get_nowait()
            except Empty:break
            if m not in p.items:p.items[m]=self.order.items(m)
            relay.add(m,q,'row')

    def cycle(self):
        policy=ColumnSource(self.order,self.seed)
        cache={}
        pending={}
        previous=None
        per=Counter()
        used=Counter()
        def left():return self.until-monotonic()
        while not self.stop.is_set() and left()>.018:
            while True:
                try:previous=self.controls.get_nowait()
                except Empty:break
            while True:
                try:policy.feedback(*self.feedback.get_nowait())
                except Empty:break
            best,warm,prices,shadow=previous
            budget=min(.10,left()-.02)
            m=None
            # Diversify around efficient periods with a new topology every fourth call.
            retry=bool(pending) and self.rng.random()<.28
            if not retry:
                m=policy.next_mix(best,warm,prices,raw=shadow,seconds=budget)
            initial=None
            style=16+self.rng.randrange(2)
            if m is None:
                if not pending:break
                good=self.rng.sample(list(pending),min(len(pending),20))
                def rank(m):
                    L=pending[m][0]
                    estimate=policy.price(m)
                    return (self.order.ideal(m)/L)*self.rng.uniform(.96,1.04)/(1+per[m]*.04)/(1+4*max(0.,L-estimate)/L)
                m=max(good,key=rank)
                per[m]+=1
                if per[m]%4 and pending[m][0]<=best.get(m,float('inf'))+.002:
                    initial=pending[m][1]
                    style=self.rng.choice((12,14,14,161))
                self.telemetry['retry']+=1
            if self.stop.is_set() or left()<=.01:break
            if m not in cache:cache[m]=self.order.items(m)
            items=cache[m]
            used[m]+=1
            q=self.w.search(items,self.rng.getrandbits(63),style,52,min(.16,left()),initial)
            if not q:continue
            L=max(x+self.order.shapes[it.shape].width for it,(x,y,a) in zip(items,q))
            if m in pending and pending[m][0]<=L:continue
            pending[m]=(L,q)
            if len(pending)>128:pending.pop(next(iter(pending)))
            if L<min(best.get(m,float('inf')),shadow.get(m,float('inf')))-1.e-6:
                self.publish.put((m,q))
        self.telemetry['distinct']=len(used)
        self.telemetry.update(policy.stats)
