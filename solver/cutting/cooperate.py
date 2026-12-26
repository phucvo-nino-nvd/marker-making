"""Fixed-angle marker portfolio. One native lane and one Sparrow lane.

Both explore from the same verified column. Independent topology search in
one lane is allowed to temporarily worsen. The other lane can immediately
build on an incoming solution. Never send a stale or unchecked result.
"""
from __future__ import annotations
from collections import Counter
import math,os,subprocess,time
import orjson
from . import strip,master
from .offer import offer_rows


class Duet:
    def __init__(self,p):
        self.p=p
        self.spent=Counter()
        self.gain=Counter()
        self.rounds=Counter()
        self.next_time=18.
        self.next_row=2.
        self.row=0
        self.disabled=False

    def candidate(self):
        p=self.p
        if not p.warm:
            return None
        # A fractional U improvement on a costly marker is worth more. A
        # previously untried marker gets a start, a stalled one loses share.
        mass=master.cost(p.warm,p.lengths)
        options=[]
        for mix,h in p.warm:
            if not 5<=len(p.items[mix])<=640:
                continue
            share=p.lengths[mix]*h/mass
            reward=self.gain[mix]/max(1.,self.spent[mix])
            score=(share**.87)*(1.+min(2.,math.sqrt(4200*reward)))
            score/=math.sqrt(1+self.spent[mix]/20.)
            options.append((score*(.70+p.rng.random()*.6),mix,h))
        return max(options)[1:] if options else None

    def advance(self,search):
        p=self.p
        s=p.s
        if not (p.warm and search.workers and len(s.accepted)>=3 and s.left()>.5):
            return
        t=s.elapsed()
        if t>=self.next_row:
            start=s.elapsed()
            changed=offer_rows(p,search,self.row)
            self.row+=1
            self.next_row=s.elapsed()+max(.27,min(1.8,5.*(s.elapsed()-start)))
            if changed:
                p.refresh(integer=True)
        if (t<self.next_time or self.disabled or s.left()<5 or not strip.available() or s.stop()):
            return
        pick=self.candidate()
        if not pick:
            self.next_time=t+4
            return
        mix,layers=pick
        before=p.lengths[mix]
        share=layers*before/master.cost(p.warm,p.lengths)
        # Grow the useful time horizon independently of total solver budget.
        # Avoid round trips on very short budgets, long markers need time
        # for topology changes to propagate through several contact chains.
        duration=min(s.left()-.18, max(5.,min(100.,(7.+t*.13)*(.6+.9*share))))
        start=time.monotonic()
        if not self.play(search,mix,duration):
            self.disabled=True
            p.stats["duet_failure"]+=1
        dt=time.monotonic()-start
        improvement=max(0.,1.-p.lengths[mix]/before)
        self.gain[mix]+=improvement
        self.spent[mix]+=dt
        self.rounds[mix]+=1
        p.stats["duet_time"]+=dt
        p.stats["duet_rounds"]+=1
        p.stats["duet_saved_mm_at_entry_layers"]+=improvement*before*layers
        p.refresh(integer=True)
        # Allow retargeting to any column. Return to the master and ordinary
        # populations even when the cooperative lane is still improving.
        self.next_time=s.elapsed()+min(35.,max(3.,dt*(.45 if improvement>.002 else .88)))

    def accept(self,mix,poses,kind):
        p=self.p
        if not poses or len(poses)!=len(p.items[mix]):
            return
        if p.update(mix,poses):
            p.stats["duet_"+kind]+=1
            p.best_unconstrained[mix]=p.lengths[mix],poses
            p.stall[mix]=0
            p.refresh()

    def play(self,search,mix,duration):
        p=self.p
        s=p.s
        # One busy native lane plus one strip lane. Return the CUDA lease
        # on its owner thread before beginning a long CPU-only episode.
        if search.population is not None and search.request_cuda:
            search.pool.submit(search.population.release_device).result()
        items=p.items[mix]
        order=p.order
        poses=p.cols[mix].poses
        until=time.monotonic()+duration
        payload=orjson.dumps(dict(W=order.width,shapes=[a.points for a in order.shapes],
            items=[(it.shape,pose[2] if order.rotation=="set" else it.angle) for it,pose in zip(items,poses)],
            initial=poses,seed=p.rng.getrandbits(63),seconds=max(0.,duration-.10),threads=1))+b"\n"
        try:
            child=subprocess.Popen([strip.BINARY],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                     stderr=subprocess.DEVNULL,env=dict(os.environ,CUDA_VISIBLE_DEVICES="",RAYON_NUM_THREADS="1"))
        except OSError:
            return False
        pending=b""
        eof=False
        def read():
            nonlocal pending,eof
            if eof:
                return
            while True:
                try:
                    chunk=os.read(child.stdout.fileno(),1<<18)
                except BlockingIOError:
                    return
                if not chunk:
                    eof=True
                    return
                pending+=chunk
                while b"\n" in pending:
                    line,pending=pending.split(b"\n",1)
                    try:
                        raw=orjson.loads(line)
                        trial=[(float(x),float(y),int(a)) for x,y,a in raw["poses"]
                               if a in (0,180) and math.isfinite(x) and math.isfinite(y)]
                    except (KeyError,TypeError,ValueError,ArithmeticError):
                        p.stats["duet_format"]+=1
                        continue
                    if len(trial)==len(items):
                        self.accept(mix,trial,"strip")
        try:
            child.stdin.write(payload)
            child.stdin.close()
            os.set_blocking(child.stdout.fileno(),False)
            k=0
            while not s.stop() and s.left()>.018:
                read()
                dt=min(.17,s.left()-.01,until-time.monotonic())
                if dt<=.002 or eof:
                    break
                k+=1
                style=12 if k%6==0 else 14
                proposal=search.workers[0].search(items,p.rng.getrandbits(63),style,48,
                                                   dt,p.cols[mix].poses)
                self.accept(mix,proposal,"native")
            read()
            if child.poll() is None:
                try:
                    child.wait(timeout=.12)
                except subprocess.TimeoutExpired:
                    p.stats["duet_timeout"]+=1
                    return True
            read()
            return child.returncode==0 and not pending
        except (BrokenPipeError,OSError):
            return False
        finally:
            if child.poll() is None:
                child.kill()
            child.wait()
            try:
                child.stdin.close()
            except OSError:
                pass
            child.stdout.close()
