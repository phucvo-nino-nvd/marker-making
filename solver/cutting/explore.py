"""Manage independent geometric searches, two CPU compute threads at most."""
from __future__ import annotations

import random
import time
from concurrent.futures import ThreadPoolExecutor, wait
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
        self.strategy = None
        if native_available():
            try:
                self.workers = [Native(self.order) for _ in range(2)]
            except (ValueError, OSError) as exc:
                session.failures[str(exc)] += 1

    def __enter__(self):
        if self.workers:
            self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="geometry")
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

    def _shorter_peer(self, items, first, task, initial):
        """Look ahead only when checking the first layout could cost an audit."""
        stats = self.s.stats
        stats["pair_opportunities"] += 1
        if self.s.left() <= .05 or self.s.stop():
            stats["pair_deferred"] += 1
            return None
        length = self.length(items, first)
        if length > self.order.max_length or (initial and length >= self.length(items, initial)):
            stats["pair_dominated"] += 1
            return None
        if task.done():
            stats["pair_ready"] += 1
        else:
            # Never spend more than a small share of a recent expensive
            # marker check waiting to discard a dominated layout.
            timeout = .002
            if getattr(self.s, "profile_check", False) is True and self.s.left() > .30:
                timeout = min(.012, max(timeout, .20*stats["marker_check_ema_s"]))
                if timeout > .002:
                    stats["check_extended_waits"] += 1
            stats["pair_waits"] += 1
            start = time.monotonic_ns()
            done, _ = wait((task,), timeout=timeout)
            stats["pair_wait_us"] += (time.monotonic_ns() - start) // 1000
            if not done:
                stats["pair_timeouts"] += 1
                return None
        # As in the streaming path, surface worker errors after yielding first.
        if task.cancelled() or task.exception() is not None:
            return None
        other = task.result()
        if other:
            stats["pair_compared"] += 1
            if self.length(items, other) < length:
                stats["pair_swaps"] += 1
                return other
        return None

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
        archive = adaptive = rival = extra = None
        if self.strategy and initial and active and attempt >= 2:
            pick = self.strategy.active(items)
            if pick:
                mix, layers = pick
                p = self.strategy.p
                adaptive = self.strategy.focus
                if len(items) <= 768:
                    archive = self.strategy.archive
                previous = p.cols[mix].poses
                before = p.lengths[mix]
        if use_population:
            dt=min(dt,.10 if attempt<5 else .24)
            first_mode=(14,40) if initial and attempt>=4 else first_mode
            stop=time.monotonic()+dt
            task=self.pool.submit(self.evolve,items,seed+1,dt,initial)
        else:
            if pressure and attempt%6 in (1,3,5):
                if archive:
                    rival = archive.take(p, mix)
                else:
                    candidate = self.scratch.pop(items, None)
                if rival or candidate:
                    alternative = rival.poses if rival else candidate[0]
                    second_mode=(14,44)
                    self.s.stats["revisits"]+=1
            self.s.stats[f"style_{second_mode[0]}"]+=1
            task=self.pool.submit(self.workers[1].search,items,seed+1,*second_mode,dt,alternative)
        if adaptive and first_mode[0] in (12, 14):
            first_mode = (adaptive.choose(first_mode[0], p.stats), first_mode[1])
            started = time.monotonic()
        else:
            adaptive = None
        self.s.stats[f"style_{first_mode[0]}"]+=1
        first=self.workers[0].search(items,seed,*first_mode,dt,initial)
        if adaptive:
            elapsed = time.monotonic() - started
        if (first and attempt in (0, 1) and not pressure
                and self.s.req.get("profile_pair") is True and not self.s.single
                and self.s.initial is None and len(self.s.accepted) >= 3):
            other = self._shorter_peer(items, first, task, initial)
            if other is not None:
                # Planner.geometry still sees both poses. Only a checked
                # improvement can displace a longer feasible fallback.
                yield other
                yield first
                return
        if first:
            yield first
        if adaptive:
            adaptive.record(p, mix, layers, before, first, first_mode[0], elapsed, "focus")
        if use_population and initial and not task.done() and stop-time.monotonic()>.012:
            extra=self.workers[0].search(items,seed+2,14,40,stop-time.monotonic(),initial)
            self.s.stats["parallel_neighborhoods"]+=1
            if extra:
                yield extra
        other=task.result()
        if other:
            if not archive and initial and active and (candidate or use_population):
                # Retain a rival topology for a few local moves, even when
                # it loses now. The checked incumbent stays in the planner.
                trial=self.length(items,other)
                incumbent=self.length(items,initial)
                age=candidate[1]+1 if candidate else 0
                scratch_peer=self.scratch.get(items)
                if (incumbent+1.e-6<trial<incumbent*1.065 and age<5
                        and (scratch_peer is None or trial<scratch_peer[2])):
                    self.scratch[items]=(other,age,trial)
            if rival:
                prior = p.lengths[mix]
            yield other
            if rival and p.cols[mix].poses is other and p.lengths[mix] < prior:
                p.stats["e_archive_productive"] += 1
                p.stats["e_archive_layer_mm"] += (prior - p.lengths[mix]) * layers
        if archive and self.s.left() > .30 and not self.s.stop():
            source = "reuse" if rival else "population" if use_population else "peer"
            archive.collect(p, mix, previous, [
                (first, 0, "native"), (extra, 0, "extra"),
                (other, rival.age + 1 if rival else 0, source)])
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
