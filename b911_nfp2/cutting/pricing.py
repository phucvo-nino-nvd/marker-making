"""Propose unmeasured marker mixes for a small, exact cutting master.

The predictor is only a way to allocate geometry time. All costs in the
integer program are derived from actual placements.
"""
from __future__ import annotations

import math
import numpy as np

from . import master


def vectors(bounds, cap):
    """Enumerate limited compositions without expanding the order into copies."""
    x,y,z,w=bounds
    for i in range(min(x,cap)+1):
        for j in range(min(y,cap-i)+1):
            for k in range(min(z,cap-i-j)+1):
                for l in range(max(0,2-i-j-k),min(w,cap-i-j-k)+1):
                    yield i,j,k,l


def exact_pairs(order, cap, candidates):
    """Two-marker decompositions from the gcd of a residual vector.

    Try saturating one size or moving one to three plies below saturation.
    This is an intentionally incomplete pricing oracle. It complements the
    general four-row integer program, which can use arbitrarily many markers.
    """
    target=order.demand
    allowed=set(candidates)
    for i,n in enumerate(target):
        if n:
            allowed.add(tuple(int(j==i) for j in range(4)))
    plans=set()
    for m in candidates:
        high=master.max_layers(m,target)
        for h in range(high,max(0,high-4),-1):
            residual=master.residual(target,m,h)
            k=math.gcd(*residual)
            if not k:
                plans.add(((m,h),))
                continue
            unit=tuple(v//k for v in residual)
            for f in range(1,min(cap//sum(unit),k)+1):
                if k%f:
                    continue
                other=tuple(v*f for v in unit)
                if m==other or other not in allowed:
                    continue
                plans.add(tuple(sorted(((m,h),(other,k//f)))))
    return sorted(plans)


class Pricing:
    """Learn local loss per unit area from measured columns of *this* order."""
    def __init__(self,order,cap=14):
        self.order=order
        self.cap=int(min(order.max_sets,cap,sum(order.demand)))
        self.base=tuple(a/order.width for a in order.areas)
        self.columns=[m for m in vectors(order.demand,self.cap) if order.fits_bounds(m)]
        self.index={m:i for i,m in enumerate(self.columns)}
        self.A=np.asarray(self.columns,dtype=float).reshape(-1,4)
        self.I=self.A@self.base
        self.high=np.asarray([master.max_layers(m,order.demand) for m in self.columns])
        self.n=self.A.sum(axis=1)
        self.X=self.features(self.A)
        self.pairs=exact_pairs(order,self.cap,self.columns)
        self.total=order.ideal(order.demand)
        self.complements={}
        for p in self.pairs:
            if len(p)==2:
                (a,h),(b,g)=p
                self.complements.setdefault(a,[]).append((h,b,g))
                self.complements.setdefault(b,[]).append((g,a,h))

    @staticmethod
    def features(A):
        n=A.sum(axis=1,keepdims=True)
        frac=A/n
        return np.hstack((frac,np.log(n)*.44,(frac**2).sum(axis=1,keepdims=True)*.25))

    def prime(self,limit=4):
        # A broad marker that covers most of the fabric, plus a small residual.
        # End waste is shared among the sets and search cost grows with size.
        ideal=self.order.ideal
        counts=self.order.counts
        def key(p):
            waste=sum(h for m,h in p)
            work=sum(sum(x*y for x,y in zip(m,counts))**1.65 for m,h in p)
            shares=[h*ideal(m)/self.total for m,h in p]
            return (waste*(1+work/17000)/(1+max(shares)),len(p),p)
        result=[]
        for p in sorted(self.pairs,key=key):
            if any(m in result for m,h in p):
                continue
            result.extend(m for m,h in sorted(p,key=lambda z:-ideal(z[0])*z[1]) if sum(m)>1)
            if len(result)>=limit:
                break
        return result[:limit]

    def offer(self,planner):
        if not self.columns:
            return None
        measured=list(planner.lengths)
        if not measured:
            return None
        untested=[i for i,m in enumerate(self.columns) if not planner.attempts[m]]
        if not untested:
            return None
        # Subsample diverse unseen vectors and always include exact complements
        # of the current solution. No optimization over file identifiers.
        group=planner.rng.sample(untested,min(192,len(untested)))
        for a,h in planner.warm:
            # Always price unobserved one-grade exchanges of basic columns.
            # These have warm starts and can also help cover the residual.
            for i,u in enumerate(a):
                if not u:
                    continue
                for j in range(4):
                    neighbor=list(a)
                    neighbor[i]-=1
                    neighbor[j]+=1
                    m=tuple(neighbor)
                    if m in self.index and not planner.attempts[m]:
                        group.append(self.index[m])
            group.extend(self.index[b] for _,b,_ in self.complements.get(a,())
                         if b in self.index and not planner.attempts[b])
        group=list(dict.fromkeys(group))
        X=self.X[group]
        A=np.asarray(measured,dtype=float)
        Y=self.features(A)
        I=A@self.base
        cost=np.asarray([planner.lengths[m] for m in measured])
        loss=cost/I-1
        delta=((X[:,None,:]-Y[None,:,:])**2).sum(axis=2)
        # Nearest-neighbour generalization, with optimism when data are sparse.
        k=min(len(measured),6)
        idx=np.argpartition(delta,k-1,axis=1)[:,:k]
        dist=np.take_along_axis(delta,idx,axis=1)
        weight=1/(.025+dist)**1.25
        average=(weight*loss[idx]).sum(axis=1)/weight.sum(axis=1)
        spread=np.sqrt((weight*(loss[idx]-average[:,None])**2).sum(axis=1)/weight.sum(axis=1))
        optimism=.12*average+.5*spread+.018*np.sqrt(dist.min(axis=1))
        predicted=self.I[group]*(1+np.maximum(0.,average-optimism))
        if planner.prices:
            value=self.A[group]@planner.prices
        else:
            value=self.I[group]*(1+np.median(loss))
        gains=(value-predicted)*self.high[group]
        ref=master.cost(planner.warm,planner.lengths)
        if planner.rng.random()<.35:
            # Price in the residual as well, not just the LP reduced cost.
            for pos,i in enumerate(group):
                a=self.columns[i]
                for h,b,g in self.complements.get(a,()):
                    if b in planner.lengths:
                        savings=ref-h*predicted[pos]-g*planner.lengths[b]
                        gains[pos]=max(gains[pos],savings)
        # Penalize extra search work when the predicted material gain is close.
        count=self.A[group]@self.order.counts
        gains-=self.total*.004*(count/180.)**1.35
        rank=np.argsort(-gains)
        choose=int(planner.rng.random()**3*min(15,len(group)))
        return self.columns[group[rank[choose]]]
