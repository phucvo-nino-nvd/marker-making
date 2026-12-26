"""D5.5. Price discrete complementary columns under in-order uncertainty.

Geometric dual mass is conditional on the columns already selected by the
Polisher. It identifies sensitivity, not an unbiased length or a grade price.
Use paired optimistic and pessimistic perturbations of local scenarios.
"""
from __future__ import annotations
from collections import OrderedDict
from itertools import combinations
import math
import time
import numpy as np

from . import master
from .model import SIZES
from ._d5_forecast import features
from ._d5_pairing import PairPeriods,Menu,PARTITIONS


def fit(reference,cost,query):
    """Four order statistics of nearby observed length / area lower bound."""
    k=min(14,len(cost))
    ix=np.minimum([0,1,3,7],k-1)
    norm=np.sum(reference*reference,axis=1)
    out=np.empty((len(query),4))
    for start in range(0,len(query),96):
        distance=norm-2.*query[start:start+96]@reference.T
        local=np.argpartition(distance,k-1,axis=1)[:,:k]
        out[start:start+len(local)]=np.sort(cost[local],axis=1)[:,ix]
    return out


class PayoffPeriods(PairPeriods):
    def __init__(self,p):
        super().__init__(p)
        self.bank=OrderedDict()
        self.scenarios=None
        self.index=None
        self.stats=None
        self.use_signal=True

    def feedback(self,m,rec,before):
        if not self.use_signal:return
        p=self.p
        o=p.order
        score=np.asarray(rec["scores"],dtype=float)
        history=rec["meta"].get("history")
        bound=rec.get("bound")
        if not history or bound is None or not math.isfinite(bound) or bound>before+.01:
            return
        if bound<o.ideal(m)-.01 or len(score)!=len(p.items[m]) or score.sum()<1.e-9:
            return
        if not np.isfinite(score).all() or np.min(score)<0.:return
        grade=np.array([SIZES.index(o.shapes[it.shape].size) for it in p.items[m]])
        base=np.asarray(m)*o.areas
        share=base/base.sum()
        pressure=np.bincount(grade,weights=score,minlength=4)/score.sum()
        pair=np.zeros((4,4))
        for i,j,x in rec["edges"]:
            if not (0<=i<len(grade) and 0<=j<len(grade) and math.isfinite(x) and x>=0.):return
            pair[grade[i],grade[j]]+=x
        if pair.sum()>1.e-10:
            pair=(pair+pair.T)/(2.*pair.sum())-np.outer(share,share)
        detail=history[-1]
        trust=detail.get("trust_mass",0.)
        artificial=detail.get("artificial_mass",0.)
        reliability=1./(1.+(trust+artificial)/max(1.,detail.get("pair_mass",0.)))
        saving=max(0.,min(.025,(before-bound)/before))
        self.bank[m]=(share,(pressure-share)/np.sqrt(share+.08),pair,reliability,saving)
        self.bank.move_to_end(m)
        if len(self.bank)>12:self.bank.popitem(last=False)
        p.stats["d55_signals"]+=1

    def encode(self):
        mixes=list(dict.fromkeys(m for menu in self.menus.values() for m in menu.mixes))
        if not mixes:return False
        ix={m:j for j,m in enumerate(mixes)}
        self.lookup={pair:np.array([ix[m] for m in menu.mixes],dtype=np.int32)
                     for pair,menu in self.menus.items()}
        self.X=X=np.asarray(mixes,dtype=float)
        self.q=features(X)
        self.A=X*np.asarray(self.p.order.areas)
        self.I=self.A.sum(axis=1)/self.p.order.width
        self.A/=self.A.sum(axis=1,keepdims=True)
        self.index=ix
        return True

    def uncertainty(self):
        if not self.bank:return np.zeros(len(self.q))
        X=features(list(self.bank))
        diff=self.q[:,None,:]-X[None,:,:]
        weight=np.exp(-3.*np.sum(diff*diff,axis=2))
        out=np.zeros(len(self.q))
        for j,(share,g,C,confidence,saving) in enumerate(self.bank.values()):
            first=np.abs((self.A-share)@g)
            second=np.abs(np.sum((self.A@C)*self.A,axis=1)-share@C@share)
            out+=weight[:,j]*confidence*(.07*first+.038*second+saving)
        return np.minimum(.025,out/(weight.sum(axis=1)+.4))

    def forecast(self):
        p=self.p
        # An unchecked raw length can inform a scenario. It cannot mark
        # a residual as feasible or substitute for a measured column.
        shadow=getattr(getattr(p,"shadow",None),"cost",{})
        train={m:l for m,l in shadow.items() if sum(m)>=3}
        train.update((m,l) for m,l in p.lengths.items() if sum(m)>=3)
        if len(train)<6:return False
        c=np.asarray([l/p.order.ideal(m) for m,l in train.items()],dtype=float)
        costs=fit(features(list(train)),np.clip(c,1.,2.),self.q)
        risk=self.uncertainty()
        # No signed preference from biased incumbent data. Preserve the
        # mean length of each base scenario and change its spread instead.
        risk=np.minimum(risk,np.maximum(costs[:,0]-1.,0.))
        self.scenarios=np.column_stack((costs-risk[:,None],costs+risk[:,None]))
        self.proxy=np.array([p.focus.price(m) for m in self.index])/self.I
        p.stats["d55_risk_sum"]+=float(risk.sum())
        p.stats["d55_risk_n"]+=len(risk)
        return True

    def options(self,key,demand,low,high):
        menu=self.menus[key]
        base,ix,(w,f)=menu.options(demand,low,high)
        if not len(ix):return base,[]
        # A line f + w c is an exact integer residual at assumed cost c.
        # Query several lower envelopes. This narrows the candidate lists,
        # so the final portfolio is not a proof of optimality.
        ref=self.lookup[key][menu.base[ix]]
        ratios=self.scenarios[ref]
        cost=f[:,None]+w[:,None]*ratios
        subset=np.unique(np.argmin(cost,axis=0))
        offers=[]
        for z in subset:
            item=menu.mix(int(ix[z]))
            possible=np.minimum(cost[z],base)
            single=float(np.maximum(0.,self.proxy[ref[z]]-ratios[z]).mean()*w[z])
            offers.append((item,possible,single))
        return base,offers

    def price(self,left,right,budget):
        x,A=left
        y,B=right
        for (col,cost,solo),other in [(a,y) for a in A]+[(b,x) for b in B]:
            slack=budget-other-cost
            gain=float(np.maximum(0.,slack).mean())
            score=gain+.24*solo+.025*min(0.,float(slack.max()))
            yield score,(col,),gain
        for a,first,va in A:
            for b,second,vb in B:
                slack=budget-first[:,None]-second[None,:]
                gain=float(np.maximum(0.,slack).mean())
                marginal=0.
                if math.isfinite(y):
                    marginal=float(np.maximum(0.,budget-first-y).mean())
                if math.isfinite(x):
                    marginal=max(marginal,float(np.maximum(0.,budget-second-x).mean()))
                # The second trial is worthwhile if the two are useful
                # together, or individually promising at the master LP.
                score=(gain-.45*marginal+.24*(va+vb)+.025*min(0.,float(slack.max())))/1.35
                yield score,((a,b) if va>=vb else (b,a)),gain

    def schedule(self):
        p=self.p
        if not p.warm or p.s.stop() or p.s.left()<.004 or not all(m in p.lengths for m in p.units):
            return
        start=time.monotonic()
        if not self.menus:
            cells=sum((x+1)*(y+1) for x,y in combinations(p.target,2))
            if (sum(x>0 for x in p.target)<2 or max(p.target)>650 or cells>750000
                or p.order.max_sets<3):
                self.skip=True
                return
            self.menus={g:Menu(p.order,g) for g in combinations(range(4),2)}
        if self.index is None and not self.encode():
            self.skip=True
            return
        if not self.forecast():
            self.after=p.s.elapsed()+.5
            return
        shadow=getattr(getattr(p,"shadow",None),"cost",{})
        for g,menu in self.menus.items():
            for m,L in p.lengths.items():menu.add(m,L)
            for m in shadow:
                i=menu.lookup.get(m)
                if i is not None:menu.active[i]=False
        incumbent=master.cost(p.warm,p.lengths)
        rows=[]
        for demand,kept in self.anchors():
            if not any(demand) or kept>=incumbent:continue
            cap=int(min(36,p.order.max_sets,sum(demand)))
            if cap<3:continue
            low=self.rng.choice((3,3,3,max(3,cap//3),max(3,cap//2)))
            high=self.rng.randint(max(low,cap//2),cap)
            group={g:self.options(g,demand,low,high) for g in self.menus}
            for a,b in PARTITIONS:
                rows.extend(self.price(group[a],group[b],incumbent-kept))
        self.rng.shuffle(rows)
        chosen=set()
        for score,proposal,gain in sorted(rows,key=lambda q:-q[0]):
            if any(m in chosen for m,h in proposal):continue
            self.queue.extend(proposal)
            chosen.update(m for m,h in proposal)
            p.stats["d55_joint"]+=int(len(proposal)>1)
            p.stats["d55_positive"]+=int(gain>0.)
            if len(chosen)>=6:break
        p.stats["d55_price_s"]+=time.monotonic()-start
        p.stats["d55_scheduled"]+=1
        self.after=p.s.elapsed()+(.55 if chosen else 2.)
