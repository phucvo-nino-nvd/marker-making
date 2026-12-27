"""Plan coordinated trials of two marker mixes via integer residual tables.

Scheduling only. Actual poses, integer allocations, checks and publication
remain on the existing Periods -> Planner -> Session path.
"""
from __future__ import annotations

from collections import Counter, deque
from itertools import combinations
import math
import random
import time

import numpy as np

from . import master
from .bands import Periods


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


def ratio(a, b, budget):
    """Maximize (budget - fa - fb) / (wa + wb), independently choosing a,b.

    w is ideal strip length * plies of an unmeasured mix. f is measured cost
    of its exact residual order. Larger ratio means less density required of
    both geometries at equal efficiency. Dinkelbach's parametric search needs
    just two independent one-dimensional scans at each step. A capped loop
    can still return a valid pair, without claiming globality beyond the lists.
    """
    wa, fa = a
    wb, fb = b
    lam = 1.
    for _ in range(14):
        i = int(np.argmin(fa+lam*wa))
        j = int(np.argmin(fb+lam*wb))
        value = (budget-fa[i]-fb[j])/(wa[i]+wb[j])
        if abs(lam-value) < 1.e-12:
            break
        lam = value
    return float(value), i, j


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


class PairPeriods(Periods):
    def __init__(self, p):
        super().__init__(p)
        self.rng = random.Random(p.s.seed ^ 0xAA5517)
        self.menus = {}
        self.queue = deque()
        self.rejected = Counter()
        self.offer = set()
        self.active = set()
        self.last_offer = None
        self.skip = False
        self.after = 0.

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

    def schedule(self):
        p = self.p
        if (not p.warm or p.s.stop() or p.s.left() < 1. or
                not all(m in p.lengths for m in p.units)):
            return
        begin = time.monotonic()
        if not self.menus:
            # Keep the optional scheduler small on unusual order counts.
            cells = sum((x+1)*(y+1) for x,y in combinations(p.target,2))
            if (sum(x>0 for x in p.target) < 2 or max(p.target)>650 or cells>750_000
                    or p.order.max_sets < 3):
                self.skip = True
                return
            self.menus = {pair: Menu(p.order,pair) for pair in combinations(range(4),2)}
        for menu in self.menus.values():
            for m,L in p.lengths.items():
                menu.add(m,L)
        old = master.cost(p.warm,p.lengths)
        # A variable material saving avoids preferring only tiny corrections
        # to an already competitive order. It is never a stopping criterion.
        goal = old*(1.-self.rng.uniform(.0003,.012))
        trials = []
        for demand, kept in self.anchors():
            available = goal-kept
            if available<=0 or not sum(demand):
                continue
            # Retain exploration of different period sizes. The ratio search
            # is exact only inside a selected finite menu for this suborder.
            cap = min(36,int(min(p.order.max_sets,sum(demand))))
            low = self.rng.choice((3,3,3,max(3,cap//3),max(3,cap//2)))
            high = self.rng.randint(max(low,cap//2),max(cap,low))
            options = {g:q.options(demand,low,high) for g,q in self.menus.items()}
            for a,b in PARTITIONS:
                x,ia,A = options[a]
                y,ib,B = options[b]
                for g,ix,(w,f),opp in ((a,ia,A,y),(b,ib,B,x)):
                    if not len(ix) or not math.isfinite(opp):
                        continue
                    r = (available-opp-f)/w
                    k = int(np.argmax(r))
                    trials.append((float(r[k]), (self.menus[g].mix(ix[k]),)))
                if len(ia) and len(ib):
                    val,i,j = ratio(A,B,available)
                    trials.append((val,(self.menus[a].mix(ia[i]),self.menus[b].mix(ib[j]))))
        self.rng.shuffle(trials)
        chosen = set()
        for value,proposal in sorted(trials,key=lambda r:-r[0]):
            if any(m in chosen for m,h in proposal):
                continue
            self.queue.extend(proposal)
            chosen.update(m for m,h in proposal)
            if len(proposal)>1:
                p.stats['pair_joint'] += 1
            if len(chosen)>=6:
                break
        p.stats['pair_schedules'] += 1
        p.stats['pair_schedule_s'] += time.monotonic()-begin
        self.after = p.s.elapsed() + (.55 if chosen else 2.5)

    def select(self):
        p = self.p
        if not self.skip and p.s.left()>.55 and self.rng.random()<.60:
            if not self.queue and p.s.elapsed() >= self.after:
                self.schedule()
            while self.queue:
                m,h = self.queue.popleft()
                if m in p.lengths:
                    continue
                self.offer.add(m)
                self.last_offer = m
                self.rejected[m] += 1
                if self.rejected[m] >= 2:
                    for menu in self.menus.values():
                        if m in menu.lookup:
                            menu.active[menu.lookup[m]] = False
                p.stats['pair_proposed'] += 1
                p.stats['pair_proposed_plies'] += h
                return m
        return super().select()

    def play(self,owner,worker,dt):
        # These are observed use counts only. Another lane may also have
        # improved that mix before the incumbent first used it.
        p = self.p
        for m,h in p.warm:
            if m in self.offer and m not in self.active:
                self.active.add(m)
                p.stats['pair_entered'] += 1
                p.stats['pair_at_entry_mm'] += p.lengths[m]*h
        self.last_offer = None
        tried = super().play(owner,worker,dt)
        if self.last_offer in p.lengths:
            p.stats['pair_approved'] += 1
        return tried
