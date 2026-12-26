"""Rank discrete cutting plans using the geometry solved for this order only."""
from __future__ import annotations
from itertools import combinations
import math
import time
import numpy as np

from . import master
from ._d5_pairing import Menu, PairPeriods, PARTITIONS


def features(mixes):
    rows = np.asarray(mixes, dtype=float).reshape((-1,4))
    sizes = rows.sum(axis=1,keepdims=True)
    return np.hstack((np.sqrt(rows/sizes),.5*np.log(sizes)))


def estimate(ref, cost, queries, rank):
    """Optimistic order statistic among nearby measurements. No extrapolation."""
    k = min(12,len(ref))
    rank = min(rank,k-1)
    squares = np.einsum('ij,ij->i',ref,ref)
    out = np.empty(len(queries))
    # Keep transient storage proportional to measurements in a single order.
    for start in range(0,len(queries),96):
        block = queries[start:start+96]
        # Omit the constant squared norm for each row.
        distance = block@ref.T
        distance *= -2.
        distance += squares
        nearest = np.argpartition(distance,k-1,axis=1)[:,:k]
        values = np.partition(cost[nearest],rank,axis=1)
        out[start:start+len(block)] = values[:,rank]
    return out


def marginal(menu, quotes, demand, low, high):
    """Optimal single new mix and ply count for this two-size residual."""
    base,ix,(w,rest) = menu.options(demand,low,high)
    if not len(ix):
        return base,math.inf,None
    total = rest+w*quotes[menu.base[ix]]
    j = int(np.argmin(total))
    return base,float(total[j]),menu.mix(ix[j])


def plans(options, budget):
    """Enumerate minima of the one- and two-new-mix subproblems."""
    for a,b in PARTITIONS:
        x,ux,first = options[a]
        y,uy,second = options[b]
        if first is not None and math.isfinite(y):
            yield budget-ux-y,(first,)
        if second is not None and math.isfinite(x):
            yield budget-uy-x,(second,)
        if first is not None and second is not None:
            yield budget-ux-uy,(first,second)


class ForecastPeriods(PairPeriods):
    def schedule(self):
        p = self.p
        if not p.warm or p.s.stop() or p.s.left()<1. or not all(m in p.lengths for m in p.units):
            return
        measurements = [m for m in p.lengths if sum(m)>=3]
        if len(measurements)<6:
            return super().schedule()
        begin = time.monotonic()
        if not self.menus:
            cells = sum((x+1)*(y+1) for x,y in combinations(p.target,2))
            if (sum(x>0 for x in p.target)<2 or max(p.target)>650 or cells>750_000
                    or p.order.max_sets<3):
                self.skip = True
                return
            self.menus = {pair:Menu(p.order,pair) for pair in combinations(range(4),2)}
        ref = features(measurements)
        costs = np.array([p.lengths[m]/p.order.ideal(m) for m in measurements])
        rank = self.rng.randrange(3)
        quotes = {}
        for key,menu in self.menus.items():
            for m,L in p.lengths.items():
                menu.add(m,L)
            quotes[key] = estimate(ref,costs,features(menu.mat),rank)
        old = master.cost(p.warm,p.lengths)
        trials = []
        for demand,kept in self.anchors():
            if old<=kept or not sum(demand):
                continue
            cap = min(36,int(min(p.order.max_sets,sum(demand))))
            low = self.rng.choice((3,3,3,max(3,cap//3),max(3,cap//2)))
            high = self.rng.randint(max(low,cap//2),max(cap,low))
            options = {g:marginal(menu,quotes[g],demand,low,high)
                       for g,menu in self.menus.items()}
            trials.extend(plans(options,old-kept))
        self.rng.shuffle(trials)
        chosen = set()
        for value,proposal in sorted(trials,key=lambda r:-r[0]):
            if any(m in chosen for m,h in proposal):
                continue
            self.queue.extend(proposal)
            chosen.update(m for m,h in proposal)
            if len(proposal)>1:
                p.stats['pair_joint'] += 1
            p.stats['pair_forecast_any'] += 1
            p.stats['pair_forecast_positive'] += value>0.
            if len(chosen)>=6:
                break
        p.stats['pair_schedules'] += 1
        p.stats['pair_schedule_s'] += time.monotonic()-begin
        self.after = p.s.elapsed() + (.55 if chosen else 2.5)
