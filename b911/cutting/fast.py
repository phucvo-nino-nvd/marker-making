"""Cold start: seek profitable short periods during continuous compression.

The first lane stays on promising incumbents. The other may try a different
column or a more disruptive placement, even if it is initially worse.
"""
from collections import Counter
from itertools import combinations_with_replacement
import math
from .cooperate import Duet
from .bands import Periods
from . import master


class Sprint(Duet):
    def __init__(self,p):
        super().__init__(p)
        self.next_time=9.
        self.next_row=1.
        self.price_at=0.
        self.periods=Periods(p)
        self.cells=[]
        self.visits=Counter()
        self.dead=Counter()
        self.promising=Counter()
        self.launches=Counter()
        self.last=Counter()
        self.cell_at=0.
        order=p.s.order
        for i,j in combinations_with_replacement(range(4),2):
            mix=tuple(int(i==k)+int(j==k) for k in range(4))
            if (master.max_layers(mix,order.demand)>0 and order.fits_bounds(mix)
                and 4<=sum(x*y for x,y in zip(mix,order.counts))<=200):
                self.cells.append(mix)

    def budget(self,t,share):
        # Large-share columns get continuous work sooner. A stalled one
        # may be revisited without preserving a stale nearest neighbour.
        return max(4.,min(132.,(6.+.32*t)*(.59+.98*share)))

    def cell(self,worker,dt):
        p=self.p
        def score(m):
            h=master.max_layers(m,p.target)
            base=p.order.ideal(m)
            price=p.focus.price(m)
            merit=p.rng.uniform(.70,1.25)*h*base
            if not self.visits[m]:
                return 3.e3*merit
            if m in p.lengths:
                # Reward close or negative reduced cost, allow restarts.
                penalty=max(0.,(p.lengths[m]-price)/base)
                merit/=1.+min(12.,240.*penalty)
                merit*=1.+min(3.,self.promising[m]**.5)
            return merit/math.sqrt(1+self.visits[m])
        m=max(self.cells,key=score)
        if m not in p.items:
            p.items[m]=p.order.items(m)
        n=self.visits[m]
        self.visits[m]+=1
        raw=None
        if n==0:
            style=64
        elif n==1 or n%8==6:
            style=17 if p.order.rotation=='free' and p.rng.random()<.44 else 16
        elif n%8==0 or m not in p.cols:
            style=p.rng.choice((0,1,2,3,4,64))
        else:
            style=161 if self.dead[m]%7==4 else p.rng.choice((12,14,14))
            raw=p.cols[m].poses
        p.stats["probe_cells"]+=1
        trial=worker.search(p.items[m],p.rng.getrandbits(63),style,62,dt,raw)
        before=p.lengths.get(m,math.inf)
        self.accept(m,trial,"cell")
        if p.lengths.get(m,math.inf)<before:
            self.dead[m]=0
            if p.lengths[m]<p.focus.price(m)*1.023:
                self.promising[m]+=1
            if p.lengths[m]<p.focus.price(m)-.005:
                self.price_at=0.
                p.stats["cell_negative"]+=1
        else:
            self.dead[m]+=1

    def alternate(self,worker,primary,k,dt):
        p=self.p
        p.relay.tick(primary)
        now=p.s.elapsed()
        if now>=self.price_at and p.s.left()>.26:
            before=master.cost(p.warm,p.lengths)
            p.refresh(integer=True)
            p.stats["relay_ip_saved_mm"]+=before-master.cost(p.warm,p.lengths)
            self.price_at=now+min(3.,.7+.008*now)
        if p.s.left()>.33 and self.cells and now>=self.cell_at:
            self.cell(worker,min(.135,dt))
            self.cell_at=now+(.01 if len(self.visits)<len(self.cells) else
                              (.23 if sum(self.promising.values())>0 else .69))
            return
        if self.polisher.play(self,dt):
            return
        if self.periods.play(self,worker,dt):
            return
        m=primary if p.rng.random()<.44 else p.focus.active()
        src=p.cols[m].poses
        bump=self.dead[m]>=4 and self.dead[m]%5==4
        style=161 if bump else (12 if k%5==1 else 14)
        before=p.lengths[m]
        trial=worker.search(p.items[m],p.rng.getrandbits(63),style,48,dt,src)
        self.accept(m,trial,"eject" if bump else "native")
        if bump:
            p.stats['ejections']+=1
        self.dead[m]=0 if p.lengths[m]<before-.0001 else self.dead[m]+1
