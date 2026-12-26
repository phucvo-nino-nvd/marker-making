"""Adaptive simultaneous compaction on the native lane, including during strip runs.

Only validated columns belonging to this solve can enter. Evaluate the improvement
against the cost of an entire plan (including layers and active substitutes).
The LP's geometric dual variables are never used as cutting-plan prices.
"""
from __future__ import annotations

import math,time
from collections import Counter
from . import master

class Polisher:
    def __init__(self,p):
        self.p=p
        self.next=4.
        self.seen={}
        self.calls=Counter()
        self.payoff=Counter()
        self.spent=Counter()
        self.cost=.00032
        self.used=0.

    def candidates(self):
        p=self.p
        total=master.cost(p.warm,p.lengths)
        plans={p.warm}
        for _,key,_ in p.s.accepted:
            if not key[2] and all(m in p.cols for m,l in key[0]):plans.add(key[0])
        best=None
        now=p.s.elapsed()
        for plan in sorted(plans):
            gap=max(0.,master.cost(plan,p.lengths)-total)
            for mix,h in plan:
                n=len(p.items[mix])
                if n<3 or n>640:continue
                L=p.lengths[mix]
                last=self.seen.get(mix)
                if last is not None and L>=last[0]-1.e-6:
                    if last[2] or now-last[1]<8.+2*self.spent[mix]:continue
                residual=max(0.,1.-p.order.ideal(mix)/L)
                moved=1. if last is None else max(0.,(last[0]-L)/last[0])
                change=min(1.,moved/.006)
                if last and not last[2]:change=max(.3,change)
                prior=min(.023,.075*residual)
                expected=(prior*(.1+.9*change)+self.payoff[mix])/(1.+self.calls[mix])
                benefit=h*L*expected-gap
                if benefit<=0:continue
                cost=.018+n*self.cost
                item=(benefit/(cost**.78),mix,h,cost)
                if best is None or item>best:best=item
        return best

    def play(self,duet,limit=.27,*,last=False):
        p=self.p
        s=p.s
        if not p.warm or p.order.rotation!='free' or s.stop() or len(s.accepted)<3:return False
        now=s.elapsed()
        if not last and (now<self.next or self.used>.105*now or s.left()<.6):return False
        maxdt=min(s.left()-.34,limit)
        if maxdt<.032:return False
        self.next=now+.7
        pick=self.candidates()
        if not pick:return False
        _,m,h,cost=pick
        from .dean_safe import compact
        n=len(p.items[m])
        if maxdt<min(.15,.4*cost):return False
        seconds=min(maxdt,.42,max(.04,cost*1.8))
        before=p.lengths[m]
        plan_before=master.cost(p.warm,p.lengths)
        begin=time.monotonic()
        p.stats['dean_calls']+=1
        rec=compact(p.order,p.items[m],p.cols[m].poses,seconds,
                    (s.seed+int(p.stats['dean_calls']))&0x7fff_ffff,
                    rounds=9 if last else 5)
        if getattr(p,'relay',None) and p.relay.enabled:
            p.relay.stream.feedback.put((m,rec,before))
        meta=rec['meta']
        p.stats['dean_rounds']+=len(meta['history'])
        p.stats['dean_'+meta['status']]+=1
        p.stats['dean_lp_s']+=rec['wall_s']
        if rec['length']<before-1.e-6 and s.left()>.18 and not s.stop():
            duet.accept(m,rec['xy'],'dean')
        dt=time.monotonic()-begin
        delta=max(0.,before-p.lengths[m])
        gain=plan_before-master.cost(p.warm,p.lengths)
        if gain>0.:
            p.stats['dean_plan_mm']+=gain
            p.stats['dean_plan_m2']+=gain*p.order.width/1.e6
        p.stats['dean_saved_mm_at_entry_layers']+=delta*h
        p.stats['dean_elapsed_s']+=dt
        self.used+=dt
        self.cost=.84*self.cost+.16*min(.0015,max(.00005,(dt-.01)/n))
        complete=bool(meta['history']) and (delta<1.e-5 or meta['status'] in ('local','degenerate'))
        self.seen[m]=(p.lengths[m],now,complete)
        self.spent[m]+=dt
        self.calls[m]+=1
        self.payoff[m]+=(delta/before)
        self.next=s.elapsed()+max(.45,min(5.,dt*(6. if gain>.4 else 14.)))
        return True
