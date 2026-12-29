"""Choose new marker mixes using previously measured costs for this order."""
from __future__ import annotations

from collections import Counter, OrderedDict, deque
from itertools import combinations
import math
import random
import time
from types import SimpleNamespace

import numpy as np

from .. import master
from .bands import Periods
from ..model import SIZES


class Table:
    """Minimum known cost for a rectangle of two-size suborders.

    A marker is usable any number of times. Incorporate it by successive
    binary groups of 1, 2, 4, ... plies. Each update reads the *previous*
    rectangle, so the union of attainable multiplicities includes all
    integers through the largest feasible repeat. As lengths decrease, old
    entries remain feasible and another pass incorporates every cheaper copy.
    """
    def __init__(self, width, height):
        self.f = np.full((width+1, height+1), np.inf)
        self.f[0,0] = 0.
        self.known = {}

    def add(self, i, j, length):
        if length >= self.known.get((i,j), math.inf):
            return
        assert i >= 0 and j >= 0 and i+j > 0 and length > 0.
        self.known[i,j] = length
        x,y = self.f.shape
        while i < x and j < y:
            new = self.f[i:,j:]
            previous = self.f[:x-i,:y-j]+length
            np.minimum(new, previous, out=new)
            i *= 2
            j *= 2
            length *= 2.


PARTITIONS = (((0,1),(2,3)), ((0,2),(1,3)), ((0,3),(1,2)))


class Menu:
    """Every allowed trial mix and every feasible integer ply count."""
    def __init__(self, order, pair):
        i,j = self.pair = pair
        x,y = order.demand[i], order.demand[j]
        self.table = Table(x,y)
        cap = int(min(36, order.max_sets, x+y))
        self.mixes = []
        area, counts = [], []
        for total in range(cap, 2, -1):
            for b in range(max(0,total-x),min(y,total)+1):
                a = total-b
                q = [0]*4
                q[i],q[j] = a,b
                m = tuple(q)
                count = a*order.counts[i]+b*order.counts[j]
                if not 8 <= count <= 590 or not order.fits_bounds(m):
                    continue
                self.mixes.append(m)
                area.append(order.ideal(m))
                counts.append(master.max_layers(m, order.demand))
        self.mat = np.asarray(self.mixes, dtype=np.int32).reshape((-1,4))
        self.total = self.mat[:,i]+self.mat[:,j]
        self.lookup = {m:p for p,m in enumerate(self.mixes)}
        self.active = np.ones(len(self.mixes),dtype=bool)
        counts = np.asarray(counts, dtype=np.int32)
        self.base = np.arange(len(self.mixes),dtype=np.int32).repeat(counts)
        self.q = (np.arange(1, len(self.base)+1, dtype=np.int32) -
                  np.repeat(np.cumsum(counts, dtype=np.int32)-counts,counts))
        self.x = self.mat[self.base,i]*self.q
        self.y = self.mat[self.base,j]*self.q
        self.w = np.asarray(area,dtype=float)[self.base]*self.q

    def add(self, m, length):
        i,j = self.pair
        if m[i]+m[j] != sum(m):
            return
        self.table.add(m[i],m[j],length)
        k = self.lookup.get(m)
        if k is not None:
            self.active[k] = False

    def options(self, remainder, lowest, highest):
        i,j = self.pair
        x,y = remainder[i], remainder[j]
        valid = self.active & (self.total >= lowest) & (self.total <= highest)
        ix = np.flatnonzero(valid[self.base] & (self.x <= x) & (self.y <= y))
        f = self.table.f
        rest = f[x-self.x[ix],y-self.y[ix]]
        if not np.isfinite(rest).all():
            keep = np.isfinite(rest)
            ix,rest = ix[keep],rest[keep]
        return float(f[x,y]), ix, (self.w[ix],rest)

    def mix(self, ix):
        return self.mixes[self.base[ix]], int(self.q[ix])


def features(mixes):
    rows = np.asarray(mixes, dtype=float).reshape((-1,4))
    sizes = rows.sum(axis=1,keepdims=True)
    return np.hstack((np.sqrt(rows/sizes),.5*np.log(sizes)))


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


class Opening(Periods):
    def __init__(self, p):
        super().__init__(p)
        self.rng = random.Random(p.s.seed ^ 0xAA5517)
        self.menus = {}
        self.queue = deque()
        self.skip = False
        self.bank=OrderedDict()
        self.scenarios=None
        self.index=None
        self.launches=0
        self.pending=deque()
        self.probed=set()
        self.hist=Counter()
        self.open_rng=random.Random(p.s.seed^0x704dc271)
        self.disabled=False

    def anchors(self):
        p = self.p
        yield p.target, 0.
        # Preserve an incumbent that already has good geometry. Explore the
        # remaining exact order with both the present and a reduced ply count.
        m,h = max(p.warm,key=lambda x:p.lengths[x[0]]*x[1])
        if h > 0:
            yield master.residual(p.target,m,h), h*p.lengths[m]
        if h >= 4:
            k = self.rng.randint(1,h-1)
            yield master.residual(p.target,m,k), k*p.lengths[m]

    def feedback(self,m,rec,before):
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


class ColumnSource:
    def __init__(self,order,seed):
        self.stats=Counter()
        self.order=order
        self.seed=int(seed)
        self.target=order.demand
        self.until=time.monotonic()
        self.busy=False
        self.enabled=order.rotation=="free" and order.max_sets>=3
        self.units=[tuple(int(j==i) for j in range(4)) for i,n in enumerate(self.target) if n]
        self.base=order.ideal(self.target)
        self.price_scale=1.
        self.time_estimate=.026
        self.turn=0
        self.worker=SimpleNamespace(seed=self.seed,order=order,stop=self.expired,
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
