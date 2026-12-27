"""Test complementary early periods while two independent Native lanes exist."""
from __future__ import annotations
from collections import Counter,deque
from itertools import combinations
import math
import random
import time
import numpy as np

from . import master
from ._d5_payoff import PayoffPeriods
from ._d5_pairing import Menu,PARTITIONS


class Opening(PayoffPeriods):
    def __init__(self,p):
        super().__init__(p)
        self.launches=0
        self.pending=deque()
        self.probed=set()
        self.hist=Counter()
        self.open_rng=random.Random(p.s.seed^0x704dc271)
        self.next_start=0.
        self.open_s=0.
        self.disabled=False

    def prepare(self):
        p=self.p
        if self.disabled:return False
        if not self.menus:
            cells=sum((x+1)*(y+1) for x,y in combinations(p.target,2))
            if (min(p.target)<=0 or max(p.target)>650 or cells>750000 or p.order.max_sets<3):
                self.disabled=True
                return False
            if sum(sum(m)>=3 for m in p.lengths)<6:return False
            self.menus={g:Menu(p.order,g) for g in combinations(range(4),2)}
        if self.index is None and not self.encode():
            self.disabled=True
            return False
        if not self.forecast():return False
        shadow=getattr(getattr(p,"shadow",None),"cost",{})
        for key,q in self.menus.items():
            for m,L in p.lengths.items():q.add(m,L)
            for m in shadow:
                i=q.lookup.get(m)
                if i is not None:q.active[i]=False
        return True

    def opening_menu(self,g):
        """Propose a high-volume coordinated replacement within one pair.

        Vary the arithmetical structure between successive proposals.
        The first cover balances demand. The second favours balanced grade
        counts within each marker. The others maximize estimated IP return.
        """
        p=self.p
        menu=self.menus[g]
        i,j=g
        old,idx,(weight,rest)=menu.options(p.target,3,36)
        if not len(idx) or not math.isfinite(old):return
        ref=self.lookup[g][menu.base[idx]]
        H=menu.q[idx]
        X=menu.mat[menu.base[idx]]
        active=np.fromiter((m not in self.probed and self.tried[m]==0 for m in menu.mixes),bool)
        ok=active[menu.base[idx]]
        both=(X[:,i]>0)&(X[:,j]>0)
        if self.launches<2 and np.any(ok&both):
            ok&=both
        if not np.any(ok):return
        # Expected material freed by displacing the measured pair solution,
        # plus opportunity to enter a mixed four-row LP outside this pair.
        cost=self.scenarios[ref]
        values=rest[:,None]+weight[:,None]*cost
        gain=np.maximum(0.,old-values).mean(axis=1)
        price=np.maximum(0.,self.proxy[ref,None]-cost).mean(axis=1)*weight
        baseline=p.order.ideal(p.target)
        volume=weight/max(1.,baseline)
        score=(gain+price)/max(1.,baseline)
        if self.launches==0:
            # Fraction of both grades replaced with the same ply count.
            coverage=np.minimum(H*X[:,i]/p.target[i],H*X[:,j]/p.target[j])
            score=(score+.06*volume)*np.sqrt(coverage)
        elif self.launches==1:
            ratio=np.minimum(X[:,i],X[:,j])/np.maximum(X[:,i],X[:,j])
            score=(score+.045*volume)*np.sqrt(ratio)
        else:
            score=score+.012*volume
        # Do not spend both first attempts on the same partition.
        score=score/math.sqrt(1.+self.hist[g])
        score[~ok]=-np.inf
        best=int(np.argmax(score))
        m,h=menu.mix(int(idx[best]))
        return float(score[best]),m,h,values[best],float(price[best])

    def pair(self):
        if not self.prepare():return ()
        p=self.p
        choices={g:self.opening_menu(g) for g in self.menus}
        old=master.cost(p.warm,p.lengths)
        ranked=[]
        for a,b in PARTITIONS:
            if choices[a] is None or choices[b] is None:continue
            va,ma,ha,ca,la=choices[a]
            vb,mb,hb,cb,lb=choices[b]
            expected=float(np.maximum(0.,old-ca[:,None]-cb[None,:]).mean())
            merit=va+vb+expected/old
            pairs=((ma,ha),(mb,hb)) if la>=lb else ((mb,hb),(ma,ha))
            ranked.append((merit,self.open_rng.random(),a,b,pairs))
        if not ranked:
            self.disabled=True
            return ()
        merit,_,a,b,pair=max(ranked)
        self.hist[a]+=1
        self.hist[b]+=1
        self.launches+=1
        self.probed.update(m for m,h in pair)
        p.stats["d57_pairs"]+=1
        p.stats["d57_plies"]+=sum(h for m,h in pair)
        return pair

    def select(self):
        # The same selected-pair sequence can be measured by the serialized
        # operator harness. During a live run start_pair consumes both lanes.
        if not self.pending and self.launches<4 and self.p.s.left()>1.:
            self.pending.extend(self.pair())
        if self.pending:
            m,h=self.pending.popleft()
            self.offer.add(m)
            return m
        return super().select()

    def start_pair(self,search):
        p=self.p
        s=p.s
        if (self.disabled or self.launches>=4 or not p.warm or len(s.accepted)<3 or
            s.initial or p.order.rotation!="free" or s.stop() or s.left()<1.3 or
            len(search.workers)!=2 or search.pool is None):
            return
        age=s.elapsed()
        if age<self.next_start or self.open_s>.25*age:return
        start=time.monotonic()
        pair=self.pair()
        p.stats["d57_schedule_s"]+=time.monotonic()-start
        if not pair:
            self.next_start=age+.12
            return
        prior=master.cost(p.warm,p.lengths)
        dt=min(.17,s.left()*.12)
        args=[]
        for m,h in pair:
            if m not in p.items:p.items[m]=p.order.items(m)
            self.tried[m]+=1
            self.offer.add(m)
            key=self.open_rng.getrandbits(63)
            style=17 if self.open_rng.random()<.42 else 16
            args.append((p.items[m],key,style,52,dt))
        future=search.pool.submit(search.workers[1].search,*args[1])
        first=search.workers[0].search(*args[0])
        second=future.result()
        for (m,h),xy in zip(pair,(first,second)):
            if not xy:continue
            p.stats["d57_constructed"]+=1
            p.duet.accept(m,xy,"period")
        if s.left()>.40 and not s.stop():
            p.refresh(integer=True)
        delta=prior-master.cost(p.warm,p.lengths)
        p.stats["d57_ip_saved_mm"]+=delta
        p.stats["d57_early_pairs"]+=1
        p.stats["d57_entry"]+=sum(m in dict(p.warm) for m,h in pair)
        self.open_s+=time.monotonic()-start
        p.stats["d57_s"]=self.open_s
        # Advance the next pair soon when the measured column changes the
        # integer master, otherwise leave more room to the original primer.
        self.next_start=s.elapsed()+(.15 if delta>1.e-5 else .6)
