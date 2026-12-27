"""Candidate pool for tentative columns. Nothing reaches the incumbent
or the output path until it has gone through the unchanged checker.
"""
import math,time
from . import master

class Shadow:
    def __init__(self,p):
        self.p=p
        self.raw={}
        self.cost={}
        self.last=0.

    def offer(self,m,poses):
        p=self.p
        if len(p.s.accepted)<3 or p.s.initial or p.order.rotation!='free' or not p.warm:
            return False
        if m in p.cols or len(poses)!=len(p.items[m]) or sum(m)==1:
            return False
        length=max(x+p.order.shapes[it.shape].width for it,(x,y,_) in zip(p.items[m],poses))
        if not math.isfinite(length) or length>p.order.max_length or length<p.order.ideal(m)-1.e-6:
            return False
        price=p.focus.price(m)
        if length<=price*1.018:
            self.raw.pop(m,None);self.cost.pop(m,None)
            return False
        if length<self.cost.get(m,math.inf):
            self.raw[m]=poses
            self.cost[m]=length
            p.stats['shadow_held']+=1
        return True

    def optimize(self):
        p=self.p
        s=p.s
        base=p.lengths
        if not self.cost or s.left()<.42:
            return master.optimize(p.target,base,min(.08,.25*s.left()),p.warm)
        # Tentative lengths inform integer pricing. Poses enter the accepted
        # pool only if the candidate plan needs them and validation succeeds.
        costs=dict(self.cost)
        costs.update(base)
        plan,prices=master.optimize(p.target,costs,min(.08,.25*s.left()),p.warm)
        if not plan:return (),prices
        accepted=True
        for m,h in plan:
            if m in base:continue
            if s.left()<.25:return (),None
            poses=self.raw.pop(m)
            self.cost.pop(m)
            t=time.monotonic()
            from .gaps import spaced
            if spaced(p,m,poses) or p.update(m,poses):
                p.best_unconstrained[m]=p.lengths[m],p.cols[m].poses
                p.stall[m]=0
                p.stats['shadow_kept']+=1
            else:
                accepted=False
                p.stats['shadow_rejected']+=1
            p.stats['shadow_check_s']+=time.monotonic()-t
        if not accepted:return (),None
        return plan,prices
