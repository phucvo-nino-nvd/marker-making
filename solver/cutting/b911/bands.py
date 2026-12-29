"""Use the native lane to explore larger periods while Sparrow is running."""
from collections import Counter,deque
from math import sqrt
from .. import master


class Periods:
    def __init__(self,p):
        self.p=p
        self.tried=Counter()
        self.retry=deque()
        self.next_time=0.
        self.templates=None
        self.stale=0
        self.previous=None

    def candidates(self):
        p=self.p
        order=p.order
        active=[i for i,d in enumerate(p.target) if d]
        for a in active:
            for b in active:
                if a>b:
                    continue
                for total in range(3,int(min(36,order.max_sets,sum(p.target)))+1):
                    if a==b:
                        counts=[total]
                    else:
                        x=p.target[a]/(p.target[a]+p.target[b])
                        counts=sorted({round(total*x),total//2,round(total*.33),round(total*.67)})
                    for j in counts:
                        if a!=b and not 0<j<total:
                            continue
                        m=[0]*4
                        m[a]+=j
                        m[b]+=total-j
                        m=tuple(m)
                        if (order.fits_bounds(m) and master.max_layers(m,p.target)>0 and
                            8<=sum(k*n for k,n in zip(order.counts,m))<=590):
                            yield m

    def select(self):
        p=self.p
        if self.templates is None:
            self.templates=list(self.candidates())
        if not self.templates:
            return None
        sample=p.rng.sample(self.templates,min(32,len(self.templates)))
        def priority(m):
            ideal=p.order.ideal(m)
            value=p.focus.price(m)
            h=master.max_layers(m,p.target)
            usefulness=max(.02,(value-ideal)/ideal)
            if m in p.lengths:
                usefulness*=max(.12,1.-6.*(p.lengths[m]-value)/ideal)
            return p.rng.uniform(.5,1.45)*min(.42,usefulness)*ideal*h/sqrt(1+self.tried[m])
        return max(sample,key=priority)

    def play(self,owner,worker,dt):
        p=self.p
        now=p.s.elapsed()
        if now<self.next_time or p.s.left()<.5:
            return False
        saved=p.stats["relay_ip_saved_mm"]
        if self.previous is not None and saved>self.previous+.01:
            self.stale=0
        self.previous=saved
        self.stale+=1
        discount=min(1.,self.stale/80)
        self.next_time=now+.27-discount*.12
        if self.retry:
            m=self.retry.popleft()
            style=p.rng.choice((12,14,14))
            poses=p.cols[m].poses
        else:
            m=self.select()
            if m is None:
                return False
            self.tried[m]+=1
            poses=None
            style=17 if p.order.rotation=='free' and p.rng.random()<.42 else 16
        if m not in p.items:
            p.items[m]=p.order.items(m)
        p.stats["periods"]+=1
        trial=worker.search(p.items[m],p.rng.getrandbits(63),style,52,dt,poses)
        before=p.lengths.get(m,float("inf"))
        owner.accept(m,trial,"period")
        if p.lengths.get(m,float("inf"))<before and p.lengths[m]<p.focus.price(m)*1.018:
            if poses is None:
                self.retry.extend([m]*3)
            p.stats["period_near"]+=1
            if p.lengths[m]<p.focus.price(m)-.01:
                p.stats["period_negative"]+=1
                owner.next_price=0.
        return True
