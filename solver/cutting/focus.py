"""Explore neighboring columns by transferring material-efficient layouts.

A trial may be unprofitable. It is never used in an order before its marker
is checked, and the integer master considers only measured lengths.
"""
from __future__ import annotations
from collections import Counter,deque
import os
from . import master, transfer


class Focus:
    def __init__(self, planner):
        self.p=planner
        self.queue=deque()
        self.seen={}
        self.score={}
        self.used=Counter()
        self.elapsed=Counter()
        self.region=None
        self.strategy=None
        if os.getenv("IU_E_ARCHIVE") or os.getenv("IU_E_ADAPT") == "1":
            from .search4e import Strategy
            self.strategy=Strategy.configured(planner)
        if os.getenv("IU_D_REGION") == "1":
            from .region4d import Region
            self.region=Region(planner)

    def track(self,m,before,time_s):
        p=self.p
        now=p.lengths.get(m)
        self.used[m]+=1
        self.elapsed[m]+=time_s
        if self.region is not None:
            self.region.track(m, before, now, time_s)
        if now is None:
            return
        # Material saved per second, per layer. The time discount prevents
        # a single large early jump from controlling the rest of the search.
        if before is not None:
            delta=max(0.,(before-now)/now)
            self.score[m]=.87*self.score.get(m,0.)+.13*delta/max(.02,time_s)

    def active(self):
        p=self.p
        # Schedule primarily by layer cost. Reward recent improvement but
        # also occasionally give plateaued high-cost layouts longer bursts.
        whole=p.order.ideal(p.target)
        values=[]
        for m,h in p.warm:
            w=h*p.lengths[m]/whole
            factor=1+min(4.,(350.*self.score.get(m,0.))**.5)
            weight=w**.91*factor/(1+min(40,p.stall[m])*.24)**.5
            values.append(weight)
        if self.region is not None and len(p.s.accepted) >= 3:
            return self.region.active(values)
        return p.rng.choices([m for m,h in p.warm],values)[0]

    def price(self,m):
        p=self.p
        if p.prices:
            return sum(x*y for x,y in zip(p.prices,m))
        return p.order.ideal(m)*master.cost(p.warm,p.lengths)/p.order.ideal(p.target)

    def reserve(self):
        # A near-basic column can pay back concentrated work in ways that
        # repeated independent short restarts on arbitrary mixtures cannot.
        p=self.p
        available=list(p.cols)
        if not available:
            return None
        pool=p.rng.sample(available,min(len(available),100))
        def potential(m):
            L=p.lengths[m]
            delta=self.price(m)-L
            gain=(delta+.032*L)*master.max_layers(m,p.target)
            return gain/(1+self.used[m]/15.)**.5
        return max(pool,key=potential)

    def neighbor(self):
        p=self.p
        if not p.warm or p.s.left()<.24:
            return
        col=p.cols
        # Mix adjacent grades and propagate a successful geometry to a
        # column which the LP values more highly. Exploration also samples
        # nonbasic donors and permits a jump of more than one grade.
        active=dict(p.warm)
        sources=list(active)
        pool=p.rng.sample(list(col),min(24,len(col)))
        sources+=sorted(pool,key=lambda m:p.order.ideal(m)/p.lengths[m],reverse=True)[:4]
        proposals=[]
        for src in dict.fromkeys(sources):
            if sum(src)<2:
                continue
            L=p.lengths[src]
            density=p.order.ideal(src)/L
            for i,n in enumerate(src):
                if n==0:
                    continue
                for j in range(4):
                    if i==j or src[j]>=p.target[j]:
                        continue
                    v=list(src)
                    v[i]-=1
                    v[j]+=1
                    m=tuple(v)
                    if not p.order.fits_bounds(m):
                        continue
                    if self.seen.get((src,m),float("inf"))<=L*1.00025:
                        continue
                    estimate=p.order.ideal(m)/density
                    if m in col and p.lengths[m]<.998*estimate:
                        continue
                    value=min(self.price(m),p.lengths.get(m,float("inf")))
                    h=master.max_layers(m,p.target)
                    # Only allocate search here. A jump must be repaired and
                    # judged using its real millimetres in the master.
                    signal=h*(value-estimate*(.991+p.rng.random()*.008))
                    proposals.append((signal,src,m))
        if not proposals:
            return
        proposals.sort(reverse=True)
        _,src,m=proposals[int(p.rng.random()**3*min(len(proposals),16))]
        self.seen[src,m]=p.lengths[src]
        return src,m

    def propagate(self,search):
        p=self.p
        proposal=self.neighbor()
        if not proposal:
            return
        src,m=proposal
        if m not in p.items:
            p.items[m]=p.order.items(m)
        items=p.items[m]
        raw=transfer.substitute(p.order,src,p.cols[src].poses,items,p.rng)
        if raw is None:
            return
        p.stats["adjacent"]+=1
        # Same slot assignment, different forces, independent CPU caches.
        dt=min(.16,p.s.left())
        k=p.rng.getrandbits(63)
        a=search.pool.submit(search.workers[1].search,items,k,11,6,dt,raw)
        b=search.workers[0].search(items,k+1,11,4,dt,raw)
        for trial in (b,a.result()):
            if trial is None or not p.update(m,trial):
                continue
            p.best_unconstrained[m]=p.lengths[m],trial
            p.stall[m]=0
            p.stats["adjacent_improvements"]+=1
            p.refresh()
        if m in p.lengths and p.lengths[m]<=self.price(m)*1.029:
            self.queue.extend([m]*p.rng.randint(2,5))

    def select(self,search):
        p=self.p
        if self.strategy is not None:
            search.strategy=self.strategy
        if not p.warm or not search.workers:
            return p.select()
        if self.queue:
            return self.queue.popleft()
        r=p.rng.random()
        if r<.16:
            self.propagate(search)
            if self.queue:
                return self.queue.popleft()
        if r<.41:
            return p.select()
        if r<.54:
            m=self.reserve()
            if m:
                self.queue.extend([m]*p.rng.randint(1,4))
                return m
        m=self.active()
        if p.stall[m]>=5 and p.rng.random()<.38:
            self.queue.extend([m]*p.rng.randint(1,4))
        return m
