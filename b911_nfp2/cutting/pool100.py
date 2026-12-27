"""Six constructors, seven compressors, two NFP workers and one coordinator."""

from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations_with_replacement
from threading import Lock,Event
from queue import SimpleQueue,Empty
from time import monotonic as clock
import os,math,random,subprocess,orjson,time
from . import master
from .column_source import ColumnSource
from .native import Native, LIB
from . import small

COMPRESS=(4,5,6,9,10,11,12)
NFP=(7, 8)  # lanes given to few-set markers

class Claims:
    """Reserve an entire mix, independently of orientation, topology and worker."""
    def __init__(self):
        self.guard=Lock()
        self.active={}
        self.tried=Counter()
        self.conflicts=0
        self.peak=0
        self.executing={}
        self.overlap=0
        self.owned=defaultdict(set)

    def acquire(self,lane,m):
        with self.guard:
            if m in self.active:
                self.conflicts+=1
                return False
            assert lane not in self.active.values()
            self.active[m]=lane
            self.peak=max(self.peak,len(self.active))
            self.tried[m]+=1
            self.owned[lane].add(m)
            return True

    def begin(self,lane,m):
        with self.guard:
            if m in self.executing.values():self.overlap+=1
            assert self.active.get(m)==lane and lane not in self.executing
            self.executing[lane]=m

    def release(self,lane,m):
        with self.guard:
            finished=self.executing.pop(lane)
            claimed=self.active.pop(m)
            assert finished==m and claimed==lane

    def snapshot(self):
        with self.guard:return dict(self.active),self.tried.copy()

def direction(m):
    n=sum(m)
    return (sum((x>0)<<i for i,x in enumerate(m)),min(5,n.bit_length()),
            tuple(int(3*x/n+.5) for x in m))

def length(order,items,xy):
    return max(x+order.shapes[it.shape].width for it,(x,y,a) in zip(items,xy))

class Frontier:
    """One shortest pose per mix. A separate checked archive protects published plans."""
    cap=100
    def __init__(self,p):
        self.p=p
        self.rows={}
        self.stats=Counter()
        self.tested=Counter()
        self.gain=Counter()
        self.last=Counter()
        self.facts={}

    def fact(self,m):
        if m not in self.facts:
            self.facts[m]=self.p.order.ideal(m),master.max_layers(m,self.p.target),direction(m)
        return self.facts[m]

    def priority(self,m,entry):
        L=entry[0]
        ideal,h,_=self.fact(m)
        price=self.p.focus.price(m)
        # Favor real length with an allowance for how much fabric the column
        # can displace if it reaches the active dual price.
        return (ideal/L + .46*(price/L-1.)+.018*math.log1p(ideal*h/10000.))

    def insert(self,m,poses,lane,elapsed):
        p=self.p
        items=p.items.setdefault(m,p.order.items(m)) if m not in p.items else p.items[m]
        if not poses or len(poses)!=len(items):return
        L=length(p.order,items,poses)
        if not math.isfinite(L) or not self.fact(m)[0]-1.e-5<=L<=p.order.max_length:return
        old=self.rows.get(m)
        if old and old[0]<=L+1.e-6:return
        if L>p.lengths.get(m,math.inf)+1.e-6:return
        if old and lane in COMPRESS:
            self.gain[m]=.7*self.gain[m]+.3*(old[0]-L)/max(.05,elapsed)
        entry=(L,poses,lane)
        if old is None and len(self.rows)==self.cap:
            active={m for m,h in p.warm}
            # Slots for the best 64 plus diverse supports, graded ratios and
            # scales. Protect active mixes and the best candidate of each rare
            # family until less useful repeated families are exhausted.
            eligible=[k for k in self.rows if k not in active]
            if not eligible:return
            ranks={k:self.priority(k,self.rows[k]) for k in eligible}
            ranks[m]=self.priority(m,entry)
            keep=max(0,64-len(active))
            rest=sorted(ranks,key=ranks.get,reverse=True)[keep:]
            counts=Counter(self.fact(k)[2] for k in (*self.rows,m))
            def survival(k):
                freq=counts[self.fact(k)[2]]
                return ranks[k]+.065/math.sqrt(freq)+.009/(1.+self.tested[k])
            drop=min(rest,key=survival)
            if drop==m:
                self.stats['pool_skipped']+=1
                return
            del self.rows[drop]
            self.stats['pool_evict']+=1
        self.rows[m]=entry
        self.stats['pool_peak']=max(self.stats['pool_peak'],len(self.rows))
        self.stats['lane%d_pool'%(lane+1)]+=1

    def sync(self):
        for m,h in self.p.warm:
            c=self.p.cols[m]
            self.insert(m,c.poses,-1,0.)
        assert len(self.rows)<=self.cap

    def ranked(self):
        p=self.p
        active=dict(p.warm)
        cost=master.cost(p.warm,p.lengths)
        share={}
        for _,key,_ in p.s.accepted:
            if not key[2] and all(m in p.lengths for m,h in key[0]):
                debt=max(0.,master.cost(key[0],p.lengths)-cost)
                for m,h in key[0]:share[m]=max(share.get(m,0),.065*h*(p.lengths[m]-self.fact(m)[0])-debt)
        values=[]
        for m,(L,q,source) in self.rows.items():
            ideal,h,_=self.fact(m)
            if not 5<=len(p.items[m])<=640:continue
            mass=active.get(m,0)*L/cost
            possible=max(.002*L,min(.015*L,.09*(L-ideal)))
            deficit=max(0.,L-p.focus.price(m))
            value=h*possible/(1.+8.*deficit/possible)
            if mass:value=active[m]*possible*2.3
            value=max(value,share.get(m,0.))
            value=(value+min(value,self.gain[m]*h*3))/(1+self.tested[m]*.43)**.64
            values.append((value,m,q,mass))
        values.sort(key=lambda u:-u[0])
        return values

class Search:
    def __init__(self,p,cpus):
        self.p=p
        self.o=p.order
        self.s=p.s
        self.cpus=cpus
        self.end=self.s.deadline-(1.12 if self.s.duration<25 else .45)
        self.stop=Event()
        self.claim=Claims()
        self.front=Frontier(p)
        self.inbox=SimpleQueue()
        self.boxes=[SimpleQueue() for _ in cpus]
        self.data=None
        self.logs=[Counter() for _ in cpus]
        self.shapes=[sh.points for sh in self.o.shapes]
        self.seen={}
        self.not_before=0.
        self.jobs=0
        self.last_fresh=-4
        self.gain_at_last={}
        self.new_in_wave=False

    def alive(self):
        return not self.stop.is_set() and clock()<self.end

    def snapshot(self):
        p=self.p
        measured={m:value[0] for m,value in self.front.rows.items()}
        measured.update(p.lengths)
        ranked=self.front.ranked()
        self.data=(measured,tuple(p.warm),tuple(p.prices) if p.prices else None,
                   [(m,q) for _,m,q,_ in ranked],dict(self.seen))
        return ranked

    def maker(self,lane):
        o=self.o
        stats=self.logs[lane]
        seed=self.s.seed^((lane+1)*0x528e92b5)
        rng=random.Random(seed)
        engine=Native(o)
        policy=ColumnSource(o,seed)
        base=master.proposed_mixes(o,12,rng)
        cells=[]
        for i,j in combinations_with_replacement(range(4),2):
            m=tuple(int(i==k)+int(j==k) for k in range(4))
            if master.max_layers(m,o.demand) and o.fits_bounds(m):cells.append(m)
        rng.shuffle(cells)
        tried=Counter()
        def fits(m):
            return (m and any(m) and min(m)>=0 and master.max_layers(m,o.demand)>0 and
                    o.fits_bounds(m) and 4<=sum(a*b for a,b in zip(m,o.counts))<=590)
        while self.alive():
            if not self.data:
                self.stop.wait(.004);continue
            measured,warm,prices,ranked,seen=self.data
            now=clock()
            mix=poses=None
            seen={**seen,**measured}
            for attempt in range(12):
                if not self.alive():break
                raw=None
                if lane<=1 and attempt<3:
                    m=policy.next_mix(measured,warm,prices,raw=seen,seconds=.085)
                    if not m:continue
                    if lane==1 and rng.random()<.42:
                        h=master.max_layers(m,o.demand)
                        rest=master.residual(o.demand,m,h)
                        scale=max(1,round(sum(rest)/max(3,sum(m))))
                        alt=tuple(round(n/scale) for n in rest)
                        if sum(alt)>1 and fits(alt) and alt not in seen:m=alt
                elif lane==8:
                    # Explore a low-ranked column or create a sparse ratio
                    # outside the leading decile, keeping a reproducible seed.
                    if len(ranked)>12 and rng.random()<.47:
                        m,raw=rng.choice(ranked[max(10,len(ranked)//2):])
                    else:
                        weights=[rng.expovariate(1.) if rng.random()<.6 else 0. for _ in o.demand]
                        n=rng.randint(2,max(3,min(36,520//max(1,min(o.counts)))))
                        m=tuple(round(n*x/max(.01,sum(weights))) for x in weights)
                        if any(m==k for k,_ in ranked[:10]):continue
                elif lane==2 and cells:
                    m=cells.pop()
                elif lane==3 and base:
                    m=tuple(base.pop())
                elif ranked:
                    m,raw=rng.choice(ranked[:min(len(ranked),18 if lane!=2 else 36)])
                    if rng.random()<(.70 if lane==3 else .46):
                        a=list(m)
                        i=rng.choice([i for i,n in enumerate(a) if n])
                        j=rng.randrange(len(a))
                        a[i]-=1
                        a[j]+=rng.choice((1,1,2,0))
                        m=tuple(a)
                        raw=None
                else:continue
                if not fits(m):continue
                if m in seen and raw is None and attempt<6:continue
                if self.claim.acquire(lane,m):
                    mix,poses=m,raw
                    break
            if mix is None:
                self.stop.wait(.002);continue
            self.claim.begin(lane,mix)
            try:
                items=o.items(mix)
                n=tried[mix]
                if poses is not None:
                    style=rng.choice((12,14,14,161)) if lane!=8 else rng.choice((161,13,14))
                elif lane in (0,1):style=16+((n+lane)%2)
                elif lane==2:style=rng.choice((64,16,17,64))
                elif lane==3:style=rng.choice((17,16,17,4))
                else:style=rng.choice((64,16,17))
                budget=min(.155,self.end-clock())
                if budget<.004:break
                q=engine.search(items,rng.getrandbits(63),style,54 if lane%2 else 62,budget,poses)
                tried[mix]+=1
                stats['searches']+=1
                if q:self.inbox.put((lane,mix,q,clock()-now))
            finally:self.claim.release(lane,mix)
        stats['native_time']=engine.stats['seconds']
        stats['pricing_time']=policy.stats['d5_wall_s']

    def compress(self,lane):
        stats=self.logs[lane]
        rng=random.Random(self.s.seed^(0x199123+lane*85137))
        from .tx_lns import Cells,search
        geometry=None
        while self.alive():
            try:job=self.boxes[lane].get(timeout=.022)
            except Empty:continue
            mix,initial,seconds=job
            self.claim.begin(lane,mix)
            start=clock()
            child=None
            try:
                items=self.o.items(mix)
                L=length(self.o,items,initial)
                budget=min(self.end-start-.08,seconds)
                if budget<.10:continue
                stats['compressions']+=1
                keep=initial
                period=max(.12,budget-min(.47,.18*budget))
                packet=dict(W=self.o.width,shapes=self.shapes,items=[(it.shape,it.angle) for it in items],
                        initial=initial,seed=rng.getrandbits(63),threads=1,seconds=period)
                child=subprocess.Popen([LIB/'strip'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL,env=dict(os.environ,RAYON_NUM_THREADS='1',CUDA_VISIBLE_DEVICES=''))
                child.stdin.write(orjson.dumps(packet)+b'\n')
                child.stdin.close()
                last=start
                for row in child.stdout:
                    if self.stop.is_set() or clock()>=self.end:break
                    result=orjson.loads(row)
                    if result['length_mm']>=L-1.e-6:continue
                    raw=result['poses']
                    if len(raw)!=len(items):continue
                    q=[(float(x),float(y),a) for x,y,a in raw]
                    if any(a not in (0,180) or not math.isfinite(x+y) for x,y,a in q):continue
                    L=length(self.o,items,q)
                    keep=q
                    stats['strip_updates']+=1
                    if clock()-last>.22:
                        self.inbox.put((lane,mix,q,clock()-start))
                        last=clock()
                if keep is not initial:self.inbox.put((lane,mix,keep,clock()-start))
                available=min(self.end,start+budget)-clock()
                if available>.085 and self.alive():
                    if geometry is None:geometry=Cells(self.o)
                    available=min(self.end,start+budget)-clock()
                    if available>.06:
                        trial,meta=search(self.o,items,keep,available,rng.getrandbits(63),mode='force',geometry=geometry)
                        stats['lp_calls']+=1
                        if length(self.o,items,trial)<L-1.e-6:
                            stats['lp_wins']+=1
                            self.inbox.put((lane,mix,trial,clock()-start))
            finally:
                if child:
                    if child.poll() is None:
                        try:child.wait(timeout=.035)
                        except subprocess.TimeoutExpired:child.kill()
                    child.wait();child.stdout.close()
                    if not child.stdin.closed:child.stdin.close()
                    if child.returncode>0:stats['strip_errors']+=1
                stats['occupied_s']+=clock()-start
                self.claim.release(lane,mix)

    def worker(self,lane):
        os.sched_setaffinity(0,{self.cpus[lane]})
        start=time.thread_time()
        if lane in NFP:small.run(self,lane)
        elif lane in COMPRESS:self.compress(lane)
        else:self.maker(lane)
        self.logs[lane]['thread_s']=time.thread_time()-start

    def challenger(self,ranked,active):
        # Price the upside of an untested marker in a counterfactual integer
        # plan. No predicted cost is ever exported or used to update the master.
        f,p=self.front,self.p
        if not p.warm or self.end-clock()<.45:return None
        warm=dict(p.warm)
        base=master.cost(p.warm,p.lengths)
        candidates={}
        costs=dict(p.lengths)
        for value,m,q,share in ranked:
            L=f.rows[m][0]
            costs[m]=min(costs.get(m,math.inf),L)
            if m in warm or m in active or f.tested[m]:continue
            ideal,h,sig=f.fact(m)
            if L<ideal+1.e-6:continue
            # A short untuned marker often has more recoverable dead space
            # than a long periodic one. Use a capped fraction of actual waste.
            n=len(p.items[m])
            frac=.34 if n<=90 else .24
            delta=min(.052*L,frac*(L-ideal))
            price=p.focus.price(m)
            penalty=max(0.,L-delta-price)
            leverage=h*max(.05,delta)/(1.+penalty/max(.01,delta))**2
            candidates[m]=(leverage,delta,price,sig)
            costs[m]=min(costs[m],L-delta)
        if not candidates:return None
        start=clock()
        plan,_=master.optimize(p.target,costs,min(.036,.10*self.s.left()),p.warm)
        f.stats['challenger_ip_s']+=clock()-start
        f.stats['challenger_calls']+=1
        if plan and master.cost(plan,costs)<base:
            useful=[(h*candidates[m][1],m) for m,h in plan if m in candidates]
            if useful:
                f.stats['challenger_plan']+=1
                return max(useful)[1]
        # Some integer complements are still missing. Explore generalizable
        # combinations with useful layer multiplicity and diverse ratios.
        diversity=Counter(f.fact(k)[2] for k in f.tested if f.tested[k])
        def rank(m):
            leverage,delta,price,sig=candidates[m]
            return leverage/math.sqrt(1.+diversity[sig])
        return max(candidates,key=rank)

    def saturated(self,ranked,active):
        f=self.front
        slot=next((row for row in ranked if row[1] not in active),None)
        if slot is None:return False
        _,mix,_,mass=slot
        # Keep the first exact-plan compression of any live mix, including a
        # small residual. The other three lanes may be holding some already.
        free=[m for _,m,_,w in ranked if w>0 and m not in active]
        if min([f.tested[m] for m in free] or [1])==0:
            f.stats['preserve_fresh']+=1
            return False
        # A wave means the last 4 ordinary jobs. One live frontier of four
        # compressions should have a chance to try a new basic column.
        if self.new_in_wave:
            f.stats['preserve_turnover']+=1
            return False
        # While there are useful unscheduled columns, preserve work on the
        # bottleneck if its value dominates the active queue and is rising.
        if mass and f.gain[mix] and self.gain_at_last.get(mix,0.)<f.gain[mix]:
            f.stats['preserve_gain']+=1
            return False
        f.stats['saturated_wave']+=1
        return True

    def dispatch(self,ranked):
        active,tried=self.claim.snapshot()
        time_left=self.end-clock()
        if time_left<=.24:return
        for lane in COMPRESS:
            if lane in NFP or lane in active.values():continue
            self.new_in_wave=(self.jobs-self.last_fresh)<4
            challenger=self.challenger(ranked,active) if lane==7 and self.saturated(ranked,active) else None
            queue=ranked if not challenger else sorted(ranked,key=lambda row:row[1]!=challenger)
            for i,(value,m,q,share) in enumerate(queue):
                if m in active:continue
                if not self.claim.acquire(lane,m):continue
                dt=(2.7+min(9.,.12*self.s.elapsed()))*(.48+1.10*min(.9,share))
                if i==0:dt*=1.20
                if m==challenger:
                    self.front.stats['challenger_started']+=1
                    dt=min(dt,3.8)
                self.boxes[lane].put((m,q,min(dt,time_left-.1)))
                self.jobs+=1
                if not self.front.tested[m]:
                    self.last_fresh=self.jobs
                    self.front.stats['first_probe']+=1
                self.gain_at_last[m]=self.front.gain[m]
                self.front.tested[m]+=1
                active[m]=lane
                break

    def advance(self):
        p=self.p
        f=self.front
        stats=f.stats
        before=master.cost(p.warm,p.lengths)
        # Tentative measurements can enter the cost model. A marker in the
        # proposed integer plan must still pass the complete original checker.
        costs=dict(p.lengths)
        for m,(L,q,src) in f.rows.items():
            if L<costs.get(m,math.inf):costs[m]=L
        start=clock()
        plan,prices=master.optimize(p.target,costs,min(.06,self.s.left()*.16),p.warm)
        stats['master_time']+=clock()-start
        stats['master_calls']+=1
        self.s.stats['master']+=1
        if prices:p.prices=prices
        if not plan or master.products(plan)!=p.target:return
        start=clock()
        ready=True
        for m,h in sorted(plan,key=lambda pair:-pair[1]*costs[pair[0]]):
            if self.s.left()<.27 or clock()>=self.end:ready=False;break
            if costs[m]>=p.lengths.get(m,math.inf)-1.e-6:continue
            L,q,lane=f.rows[m]
            from .gaps import spaced
            if not (spaced(p,m,q) or p.update(m,q)):
                del f.rows[m]
                stats['failed_marker']+=1
                ready=False
                continue
            stats['lane%d_kept'%(lane+1)]+=1
            p.best_unconstrained[m]=p.lengths[m],p.cols[m].poses
            p.stall[m]=0
        if ready:p.plan_set.add(plan)
        if p.touched or (ready and plan!=p.warm):
            p.refresh()
            stats['gain_m2']+=(before-master.cost(p.warm,p.lengths))*self.o.width/1.e6
        stats['check_time']+=clock()-start
        f.sync()

    def run(self):
        p=self.p
        os.sched_setaffinity(0,{self.cpus[-1]})
        future=[]
        stats=self.front.stats
        try:
            # Construct exact-demand, independently valid alternatives before
            # introducing any speculative columns into the master.
            for m in p.units:
                self.o.validate_mix(m)
                p.quick(m,[0])
            p.refresh(integer=True)
            p.alternatives()
            if not p.warm:raise RuntimeError('no initial feasible plan')
            self.front.sync()
            self.snapshot()
            with ThreadPoolExecutor(max_workers=len(self.cpus)-1,thread_name_prefix='planner') as pool:
                try:
                    future=[pool.submit(self.worker,i) for i in range(len(self.cpus)-1)]
                    next_snapshot=next_master=0.
                    changed=False
                    while self.alive() and not self.s.stop():
                        for job in future:
                            if job.done():job.result()
                        for i in range(72):
                            try:lane,m,q,cost=self.inbox.get(timeout=.008 if i==0 else 0.)
                            except Empty:break
                            L=length(self.o,self.o.items(m),q)
                            if L>=self.seen.get(m,math.inf)-1.e-6:continue
                            self.seen[m]=L
                            self.front.insert(m,q,lane,cost)
                            changed=True
                        now=clock()
                        if changed and now>=next_master and self.s.left()>.31:
                            self.advance()
                            next_master=now+(.12 if self.s.elapsed()<4 else .32)
                            changed=False
                        if now>=next_snapshot:
                            self.dispatch(self.snapshot())
                            if now>=self.not_before:
                                key='at_'+str(int(self.s.elapsed()))+'_'
                                stats[key+'distinct']=len(self.claim.tried)
                                stats[key+'returned']=len(self.seen)
                                stats[key+'compressed']=len(self.front.tested)
                                stats[key+'size']=len(self.front.rows)
                                self.not_before=now+4.95
                            next_snapshot=clock()+.052
                    if changed and self.s.left()>.2 and clock()<self.end:self.advance()
                finally:self.stop.set()
            for job in future:job.result()
            p.alternatives()
            stats.update(dict(distinct_returned=len(self.seen),distinct_mixes=len(self.claim.tried),distinct_ratios=len({direction(m) for m in self.claim.tried}),
                              distinct_compressed=len(self.front.tested),pool_final=len(self.front.rows),
                              pool_families=len({direction(m) for m in self.front.rows}),peak_active=self.claim.peak,
                              avoided_overlap=self.claim.conflicts,live_conflicts=self.claim.overlap))
            for lane in range(len(self.cpus)-1):
                stats['lane%d_distinct'%(lane+1)]=len(self.claim.owned[lane])
                for k,v in self.logs[lane].items():stats['lane%d_'%(lane+1)+k]+=v
            self.s.stats.update({'pool100_'+k:v for k,v in stats.items()})
        finally:
            self.stop.set()
            os.sched_setaffinity(0,set(self.cpus))
