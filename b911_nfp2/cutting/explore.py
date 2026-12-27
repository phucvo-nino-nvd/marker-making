"""Manage independent geometric searches, two CPU compute threads at most."""
from __future__ import annotations

import os
import random
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

from .native import Native, native_available
from .quick import pack


class Portfolio:
    def __init__(self, session):
        self.s = session
        self.order = session.order
        self.rng = random.Random(session.seed)
        self.workers = []
        self.pool = None
        self.population = None
        self.gpu_stack = ExitStack()
        self.request_cuda = False
        self.scratch = {}
        self.polished = {}
        if native_available():
            try:
                self.workers = [Native(self.order) for _ in range(2)]
            except (ValueError, OSError) as exc:
                session.failures[str(exc)] += 1

    def __enter__(self):
        if self.workers:
            cpus=sorted(os.sched_getaffinity(0),key=lambda i:i%64)
            pin=(len(cpus)==4 and self.s.req.get('device')=='cpu')
            init=(lambda:os.sched_setaffinity(0,{cpus[1]})) if pin else None
            self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="geometry", initializer=init)
        return self

    def __exit__(self, *exc):
        if self.pool:
            # CUDA allocations must be released on their owning thread.
            self.pool.submit(self.gpu_stack.close).result()
            self.pool.shutdown(wait=True)
        if self.population is not None:
            for k,v in self.population.stats.items():
                self.s.stats["population_"+k] += v
            self.population.close()
        for w in self.workers:
            for k, v in w.stats.items():
                self.s.stats["native_"+k] += v

    def evolve(self,items,seed,seconds,initial):
        """A persistent insertion-order population on the second CPU only."""
        worker = self.workers[1]
        if self.population is None and self.s.stats["population_disabled"]==0:
            try:
                from .population import Population, population_available
                if population_available():
                    from .device import configured
                    self.request_cuda = (self.s.req.get("device")=="gpu" and
                                         self.s.duration>=12 and bool(configured()))
                    self.population=Population(worker,rows=192,cuda=None if self.request_cuda else False)
                    if self.request_cuda:
                        self.gpu_stack.enter_context(self.population.accelerated())
                else:
                    self.s.stats["population_disabled"]+=1
            except (ImportError, AttributeError, OSError, ValueError) as exc:
                self.s.stats["population_disabled"]+=1
                self.s.failures[str(exc)]+=1
        if self.population is None:
            return worker.search(items,seed,4,68,seconds,initial)
        start=time.monotonic()
        if self.request_cuda and self.s.left()<4 and not self.population.stats["acquired"]:
            self.population.cuda=False
        trial=self.population.search(items,seed,seconds*.8,initial)
        self.s.stats["gpu_layouts"]=self.population.stats["cuda_layouts"]
        left=seconds-(time.monotonic()-start)
        if trial is not None and left>.002:
            improved=worker.search(items,seed+1,11,4,left,trial)
            if improved and self.length(items,improved)<self.length(items,trial):
                return improved
            return trial
        return trial

    def length(self,items,poses):
        return max(x+self.order.shapes[it.shape].width for it,(x,y,a) in zip(items,poses))

    def batch(self, items, attempt=0, initial=None, seconds=None, *, stall=0, active=False):
        """Each side has its own no-fit cache, RNG and scratch memory."""
        seed = self.rng.getrandbits(63)
        if not self.workers:
            yield pack(self.order, items, min(attempt,3), seed)
            return
        # Construct quickly, then budget complete neighborhoods, interspersed
        # with new orders of insertion and continuously movable strip edges.
        dt = max(.001, self.s.left()) if seconds is None else seconds
        levels = 56 if attempt < 4 else self.rng.choice([45,66,88,112])
        if attempt == 0:
            pair = ((0, levels), (1, levels))
        elif attempt == 1:
            pair = ((2, levels), (3, levels))
        elif initial is None:
            pair = ((4, levels), (64, levels))
        else:
            if attempt == 2:
                pair = ((11, 5), (64, levels))
            elif attempt%6 == 0:
                pair = ((4, levels), (64, levels))
            elif attempt%6 == 1:
                pair = ((10, 12), (11, 5))
            elif attempt%6 == 2:
                pair = ((14, 40), (64, levels))
            else:
                pair = ((14, 40), (12 if attempt%5==0 else 14, 40))
            dt = min(dt, .1 if attempt < 5 else .24)
        # Cap each island slice even when a prior layout could not be
        # constructed or the quick layout already beat every native result.
        use_population = (attempt>=2 and attempt%6 in (0,2,4) and dt>.01
                          and self.s.initial is None and len(items)<=768)
        pressure = initial is not None and active and stall>=3
        first_mode,second_mode = pair
        candidate = None
        alternative=initial
        if use_population:
            dt=min(dt,.10 if attempt<5 else .24)
            first_mode=(14,40) if initial and attempt>=4 else first_mode
            stop=time.monotonic()+dt
            task=self.pool.submit(self.evolve,items,seed+1,dt,initial)
        else:
            if pressure and items in self.scratch and attempt%6 in (1,3,5):
                candidate=self.scratch.pop(items)
                alternative=candidate[0]
                second_mode=(14,44)
                self.s.stats["revisits"]+=1
            self.s.stats[f"style_{second_mode[0]}"]+=1
            task=self.pool.submit(self.workers[1].search,items,seed+1,*second_mode,dt,alternative)
        self.s.stats[f"style_{first_mode[0]}"]+=1
        first=self.workers[0].search(items,seed,*first_mode,dt,initial)
        if first:
            yield first
        if use_population and initial and not task.done() and stop-time.monotonic()>.012:
            extra=self.workers[0].search(items,seed+2,14,40,stop-time.monotonic(),initial)
            self.s.stats["parallel_neighborhoods"]+=1
            if extra:
                yield extra
        other=task.result()
        if other:
            if initial and active and (candidate or use_population):
                # Retain a rival topology for a few local moves, even when
                # it loses now. The checked incumbent stays in the planner.
                trial=self.length(items,other)
                incumbent=self.length(items,initial)
                age=candidate[1]+1 if candidate else 0
                rival=self.scratch.get(items)
                if (incumbent+1.e-6<trial<incumbent*1.065 and age<5
                        and (rival is None or trial<rival[2])):
                    self.scratch[items]=(other,age,trial)
            yield other
        if pressure and stall%15==5 and self.s.left()>.35:
            from . import strip
            before=self.length(items,initial)
            if strip.available() and before<self.polished.get(items,float("inf"))-.05:
                self.polished[items]=before
                self.s.stats["lp_attempts"]+=1
                out=strip.compact(self.order,items,initial,seed+3,min(.24,self.s.left()-.08))
                if out:
                    self.s.stats["lp_shorter"]+=1
                    yield out

    def polish(self, items, poses):
        if not self.workers:
            return None
        return self.workers[0].search(items, self.rng.getrandbits(63), 10, 15,
                                      min(.15,self.s.left()),poses)
