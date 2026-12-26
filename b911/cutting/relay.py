"""Asynchronous column construction and compression, on the live order only.
A single owner checks, updates and publishes. Workers never read mutable planner state.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import math,os,time,random,subprocess
import orjson
from . import master
from .native import Native,LIB
from .bands import Periods

class Relay:
    def __init__(self,p,policy):
        self.p=p
        self.policy=policy
        self.enabled=(len(os.sched_getaffinity(0))==4 and not p.s.initial and not p.s.constraints
                      and p.order.rotation=='free' and p.s.duration>=6 and p.s.req.get('device')=='cpu')
        self.active=None
        self.child=None
        self.fut=None
        self.held={}
        self.counters=Counter()
        self.visits=Counter()
        self.attempts=Counter()
        self.improved=Counter()
        self.spend=Counter()
        self.rng=random.Random(p.s.seed^0x5a55d100)
        self.pending=b''
        self.last_master=0.
        self.next_strip=1.7
        self.next_tick=0.
        self.banned=False
        self.catalogue=None

    def __enter__(self):
        if self.enabled:
            self.cpus=sorted(os.sched_getaffinity(0),key=lambda i:i%64)
            assert len({c%64 for c in self.cpus})==4
            self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='aux-column',
                  initializer=lambda:os.sched_setaffinity(0,{self.cpus[2]}))
            self.w=Native(self.p.order)
            from .stream import Stream
            self.stream=Stream(self.p.order,self.p.s.seed,self.w)
            os.sched_setaffinity(0,{self.cpus[0]})
        return self

    def __exit__(self,*exc):
        if not self.enabled:return
        try:
            self.end_child()
        finally:
            self.stream.stop.set()
            os.sched_setaffinity(0,set(self.cpus))
            self.pool.shutdown(wait=True,cancel_futures=True)
            if self.stream.fut:self.stream.fut.result()
            self.counters.update(self.stream.telemetry)
            self.counters.update({'kernel_'+k:v for k,v in self.w.stats.items()})
            self.p.stats.update({'relay4_'+k:v for k,v in self.counters.items()})

    def choose(self,primary):
        p=self.p
        # Recompute priorities against the current integer plan, penalizing
        # work on the focal marker and allowing promising reserve plans.
        plans={p.warm}
        for _,key,_ in p.s.accepted:
            if not key[2] and all(m in p.lengths for m,h in key[0]):
                plans.add(key[0])
        best=None
        cost=master.cost(p.warm,p.lengths)
        for plan in sorted(plans):
            debt=max(0.,master.cost(plan,p.lengths)-cost)
            for m,h in plan:
                if len(p.items[m])<5 or len(p.items[m])>640:continue
                L=p.lengths[m]
                raw=h*(L-p.order.ideal(m))
                guess=.07*raw
                gain=self.improved[m]/max(self.spend[m],2.)
                score=(guess-debt+h*min(.03*L,3.*gain))/math.sqrt(1+self.spend[m]/9.)
                if score<=0.:continue
                if primary==m:score*=.05
                if self.policy=='split' and self.visits[m]==0:score*=1.5
                score*=self.rng.uniform(.9,1.1)
                cand=(score,m,h,L*h/cost)
                if best is None or cand>best:best=cand
        return best

    def launch(self,primary):
        p=self.p
        s=p.s
        pick=self.choose(primary)
        if not pick or s.left()<1.15:return
        score,m,h,share=pick
        dt=min(s.left()-.44, 3.+(.18*s.elapsed()+4.)*min(1.3,share+.18))
        if dt<.65:return
        items=p.items[m]
        poses=p.cols[m].poses
        data=orjson.dumps(dict(W=p.order.width,shapes=[sh.points for sh in p.order.shapes],
                items=[(it.shape,it.angle) for it in items],initial=poses,
                seed=self.rng.getrandbits(63),threads=1,seconds=dt-.08))+b'\n'
        if hasattr(s,'trace_episode'):s.trace_episode(m,data,p.lengths[m],s.elapsed())
        self.started=s.elapsed()
        self.cutoff=self.started+dt+.16
        self.active=m
        self.pending=b''
        self.visits[m]+=1
        self.counters['episodes']+=1
        try:
            self.child=subprocess.Popen(['taskset','-c',str(self.cpus[3]),LIB/'strip'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,env=dict(os.environ,CUDA_VISIBLE_DEVICES='',RAYON_NUM_THREADS='1'))
            self.child.stdin.write(data)
            self.child.stdin.close()
            os.set_blocking(self.child.stdout.fileno(),False)
        except OSError:
            self.counters['error']+=1
            self.banned=True
            self.end_child()

    def end_child(self):
        child=self.child
        self.child=None
        m=self.active
        self.active=None
        if child is None:return
        elapsed=self.p.s.elapsed()-self.started
        self.counters['strip_s']+=elapsed
        self.spend[m]+=elapsed
        if child.poll() is None:
            child.kill()
            self.counters['cancel']+=1
        child.wait()
        child.stdout.close()
        try:child.stdin.close()
        except OSError:pass

    def add(self,m,poses,kind):
        p=self.p
        if len(poses)!=len(p.items[m]):return
        if any(a not in (0,180) or not math.isfinite(x+y) for x,y,a in poses):return
        length=max(x+p.order.shapes[it.shape].width for it,(x,y,a) in zip(p.items[m],poses))
        if length>p.order.max_length or length>=min(p.lengths.get(m,math.inf),p.shadow.cost.get(m,math.inf))-1.e-6:return
        if m not in self.held or self.held[m][0]>length:self.held[m]=length,poses,kind
        self.counters[kind+'_offers']+=1

    def drain(self):
        child=self.child
        m=self.active
        finished=child.poll() is not None
        while True:
            try:q=os.read(child.stdout.fileno(),1<<18)
            except BlockingIOError:break
            if not q:break
            self.pending+=q
            while b'\n' in self.pending:
                row,self.pending=self.pending.split(b'\n',1)
                try:
                    xy=orjson.loads(row)['poses']
                    poses=[(float(x),float(y),a) for x,y,a in xy]
                    self.add(m,poses,'strip')
                except (KeyError,ValueError,TypeError,OverflowError):
                    self.counters['bad_format']+=1
        if finished or self.p.s.elapsed()>self.cutoff:
            self.end_child()

    def pick_native(self):
        p=self.p
        if self.catalogue is None:
            self.catalogue=list(Periods(p).candidates())
        if not self.catalogue:return None
        rng=self.rng
        if rng.random()<.17 and p.warm:
            choices=[(m,h) for m,h in p.warm if m!=self.active and len(p.items[m])<=640]
            if choices:
                m,h=rng.choices(choices,[h*p.lengths[m] for m,h in choices])[0]
                return m,p.cols[m].poses,rng.choice((12,14,161))
        group=rng.sample(self.catalogue,min(35,len(self.catalogue)))
        def key(m):
            h=master.max_layers(m,p.target)
            ideal=p.order.ideal(m)
            price=p.focus.price(m)
            # A large, balanced high-mass column can displace several active markers.
            rem=sum(x>h*y for x,y in zip(p.target,m) if y)
            L=p.lengths.get(m,p.shadow.cost.get(m,price))
            weigh=1./(1+35*max(0.,L-price)/ideal)
            value=max(.018*ideal,min(price-ideal,.32*ideal))
            return value*h*weigh*rng.uniform(.65,1.4)/((1+.22*rem)*math.sqrt(1.+self.attempts[m]))
        m=max(group,key=key)
        return m,None,16+rng.randrange(2)

    def native(self):
        p=self.p
        if self.fut is not None:
            if not self.fut.done():return
            proposals=self.fut.result()
            self.fut=None
            for m,trial in proposals:
                if trial:self.add(m,trial,'row')
        dt=min(.28,p.s.left()-.32)
        if dt<.06:return
        jobs=[]
        for _ in range(3):
            selected=self.pick_native()
            if selected is None:break
            m,poses,mode=selected
            if m not in p.items:p.items[m]=p.order.items(m)
            self.attempts[m]+=1
            jobs.append((m,p.items[m],self.rng.getrandbits(63),mode,poses))
        if not jobs:return
        def run(stop):
            rows=[]
            for m,items,seed,style,initial in jobs:
                left=stop-time.monotonic()
                if left<=.005:break
                trial=self.w.search(items,seed,style,52,min(.16,left),initial)
                if trial is not None:rows.append((m,trial))
            return rows
        self.fut=self.pool.submit(run,time.monotonic()+dt)

    def collect(self):
        p=self.p
        if not self.held:return
        active=dict(p.warm)
        def value(m):
            L,q,kind=self.held[m]
            old=p.lengths.get(m,p.focus.price(m))
            diff=old-L
            if m in active:return (2,diff*active[m])
            return (int(diff>=0),diff*master.max_layers(m,p.target))
        # Only the owner accesses the unchanged validator. Noncompetitive
        # columns in the shadow pool can enter later through an integer plan.
        begin=time.monotonic()
        for m in sorted(self.held,key=value,reverse=True):
            if p.s.left()<.22 or p.s.stop() or time.monotonic()-begin>.04:break
            L,poses,kind=self.held.pop(m)
            old=p.lengths.get(m,math.inf)
            if L>=old-1.e-7:continue
            if kind=='row' and p.shadow.offer(m,poses):continue
            before=master.cost(p.warm,p.lengths)
            p.duet.accept(m,poses,'side_'+kind)
            end=p.lengths.get(m,math.inf)
            if end<old:
                self.counters[kind+'_kept']+=1
                if kind=='strip':self.improved[m]+=old-end
                self.counters[kind+'_m2']+=(before-master.cost(p.warm,p.lengths))*p.order.width/1.e6
        self.counters['check_s']+=time.monotonic()-begin
        if len(self.held)>18:
            for m in sorted(self.held,key=value,reverse=True)[18:]:self.held.pop(m)

    def tick(self,primary=None):
        p=self.p
        if not self.enabled or not p.warm or p.s.left()<.2 or len(p.s.accepted)<3 or p.s.stop():return
        now=p.s.elapsed()
        if now<self.next_tick:return
        self.next_tick=now+.012
        self.counters['ticks']+=1
        if self.child is not None:self.drain()
        if self.child is None and not self.banned and now>=self.next_strip:self.launch(primary)
        self.stream.tick(self)
        self.collect()
