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


class _StripQueue:
    """Read one bounded batch. Rust writes complete, improving JSON lines."""

    def __init__(self, count, stats):
        self.count = count
        self.stats = stats
        self.pending = bytearray()
        self.eof = False

    def drain(self, fd, until, stop):
        stats = self.stats
        batch = []
        lines = size = 0
        # Bound both calls on a continuously writable pipe and incomplete
        # frames. A well-formed row has at most 640 (f64, f64, i16) tuples.
        end = min(until, time.monotonic() + .010)
        while lines < 32 and time.monotonic() < end and not stop():
            pos = self.pending.find(b"\n")
            if pos < 0:
                if len(self.pending) >= 65536:
                    stats["duet_format"] += 1
                    raise OSError("oversized strip record")
                if size >= 262144:
                    break
                start = time.monotonic()
                try:
                    chunk = os.read(fd, 65536 - len(self.pending))
                except BlockingIOError:
                    return batch
                finally:
                    stats["duet_read_s"] += time.monotonic() - start
                if not chunk:
                    self.eof = True
                    return batch
                size += len(chunk)
                stats["duet_read_bytes"] += len(chunk)
                self.pending.extend(chunk)
                continue
            start = time.monotonic()
            lines += 1
            stats["duet_lines"] += 1
            line = self.pending[:pos]
            del self.pending[:pos+1]
            try:
                poses = orjson.loads(line)["poses"]
                if len(poses) != self.count:
                    raise ValueError
                trial = [(float(x), float(y), int(a)) for x, y, a in poses
                         if a in (0, 180) and math.isfinite(x) and math.isfinite(y)]
                if len(trial) != self.count:
                    raise ValueError
                batch.append((trial, "strip"))
            except (KeyError, TypeError, ValueError, ArithmeticError):
                stats["duet_format"] += 1
            finally:
                stats["duet_parse_s"] += time.monotonic() - start
        stats["duet_queue_limit"] += 1
        return batch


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
        self.profile = getattr(p.s, "profile_duet", False) is True
        self.schedule = getattr(p, "schedule", None) if self.profile else None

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
        region = getattr(getattr(p, "focus", None), "region", None)
        if options and region is not None:
            return region.candidate(options, self)
        return max(options)[1:] if options else None

    def advance(self,search):
        p=self.p
        s=p.s
        if not (p.warm and search.workers and len(s.accepted)>=3 and s.left()>.5):
            return
        if self.profile and (s.stop() or s.left() <= .5 + self._accept_budget()):
            return
        if self.schedule is not None:
            self.schedule.sample("focus")
            if s.left() <= p._tail() + .4:
                return
        t=s.elapsed()
        row_due = t >= self.next_row
        if row_due and self.schedule is not None:
            # Row search can spend substantially more than its nominal 400 ms
            # in a synchronous kernel before update and publication. Avoid
            # starting another one at the tail, leaving ordinary Focus active.
            reserve = max(1.35, 1.2 * p.stats["sched_row_max_s"])
            if s.left() <= p._tail() + reserve:
                p.stats["sched_row_deferred"] += 1
                self.next_row = math.inf
                row_due = False
        if row_due:
            start=s.elapsed()
            changed=offer_rows(p,search,self.row)
            self.row+=1
            if self.schedule is not None:
                p.stats["sched_row_max_s"] = max(p.stats["sched_row_max_s"], s.elapsed()-start)
            self.next_row=s.elapsed()+max(.27,min(1.8,5.*(s.elapsed()-start)))
            if changed:
                self._refresh(integer=True)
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
        if getattr(p,"research",None) and p.research.finish_window:
            duration = min(duration, s.left() - p.research.finish_window)
            if duration < 5.:
                return
        if self.schedule is not None:
            duration = min(duration, s.left() - p._tail())
            if duration < 5.:
                return
            self.schedule.begin(duration)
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
        self._refresh(integer=True)
        # Allow retargeting to any column. Return to the master and ordinary
        # populations even when the cooperative lane is still improving.
        delay = self.schedule.finish() if self.schedule is not None else (.45 if improvement>.002 else .88)
        self.next_time=s.elapsed()+min(35.,max(3.,dt*delay))

    def _accept_budget(self):
        # The checker and publication are synchronous. Leave room for the
        # slowest complete accept so far, plus some scheduler variability.
        return max(.05, 1.25 * self.p.stats["duet_accept_max_s"])

    def _refresh(self, *, integer=False, until=math.inf):
        p = self.p
        if not self.profile:
            return p.refresh(integer=integer)
        stats = p.stats
        need = max(.025, 1.25 * stats["duet_refresh_max_s"]) + (.10 if integer else 0.)
        if p.s.stop() or min(p.s.left(), until - time.monotonic()) <= need:
            stats["duet_refresh_clipped"] += 1
            return
        start = time.monotonic()
        p.refresh(integer=integer)
        elapsed = time.monotonic() - start
        stats["duet_refresh_s"] += elapsed
        stats["duet_refresh_max_s"] = max(stats["duet_refresh_max_s"], elapsed)

    def accept(self,mix,poses,kind,*,until=math.inf):
        p=self.p
        if not poses or len(poses)!=len(p.items[mix]):
            return
        if p.update(mix,poses):
            p.stats["duet_"+kind]+=1
            p.best_unconstrained[mix]=p.lengths[mix],poses
            p.stall[mix]=0
            self._refresh(until=until)
            if self.profile:
                return True

    def _ranked(self, mix, batch, until):
        """Use the planner's own length bound. Never trust strip's length_mm."""
        p = self.p
        stats = p.stats
        items = p.items[mix]

        def length(entry):
            return max(x + p.order.shapes[it.shape].width
                       for it, (x, _, _) in zip(items, entry[0]))

        for i, (poses, kind) in enumerate(sorted(batch, key=length)):
            if length((poses, kind)) > p.lengths[mix] - 1e-7:
                stats["duet_dominated"] += len(batch) - i
                break
            if p.s.stop() or min(p.s.left(), until - time.monotonic()) <= self._accept_budget():
                stats["duet_accept_clipped"] += len(batch) - i
                break
            if i:
                stats["duet_fallback"] += 1
            start = time.monotonic()
            if kind == "pulse":
                old = p.lengths[mix]
                incumbent = p.s.accepted[0][2]["score"]["length_mm"]
            changed = self.accept(mix, poses, kind, until=until)
            elapsed = time.monotonic() - start
            stats["duet_accept_s"] += elapsed
            stats["duet_accept_max_s"] = max(stats["duet_accept_max_s"], elapsed)
            if changed:
                if kind == "pulse":
                    stats["extra_pulse_accepted"] += 1
                    stats["extra_pulse_marker_mm"] += old - p.lengths[mix]
                    stats["extra_pulse_mm"] += max(
                        0., incumbent - p.s.accepted[0][2]["score"]["length_mm"])
                stats["duet_dominated"] += len(batch) - i - 1
                break

    def _bounded(self, search, mix, child, payload, deadline):
        p = self.p
        s = p.s
        stats = p.stats
        items = p.items[mix]
        queue = _StripQueue(len(items), stats)
        until = deadline - .050  # reserve process teardown inside the round
        try:
            fd = child.stdout.fileno()
            os.set_blocking(fd, False)
            writer = child.stdin.fileno()
            os.set_blocking(writer, False)
            pending = memoryview(payload)
            while pending:
                if s.stop() or time.monotonic() >= until:
                    stats["duet_clipped"] += 1
                    return True
                try:
                    pending = pending[os.write(writer, pending):]
                except BlockingIOError:
                    time.sleep(.001)
            child.stdin.close()
            proposal = None
            kind = "native"
            strategy = getattr(getattr(p, "focus", None), "strategy", None)
            adaptive = strategy.duet if strategy is not None else None
            pending = None
            research = getattr(p, "research", None)
            plateau = research.plateau(mix) if research is not None else None
            k = 0
            while not s.stop() and time.monotonic() < until:
                batch = queue.drain(fd, until, s.stop)
                if proposal and len(proposal) == len(items):
                    batch.append((proposal, kind))
                self._ranked(mix, batch, until)
                if pending:
                    adaptive.record(p, mix, *pending, "duet")
                    pending = None
                if queue.eof:
                    try:
                        rc = child.wait(timeout=max(0., min(.010, until - time.monotonic())))
                        return rc == 0 and not queue.pending
                    except subprocess.TimeoutExpired:
                        stats["duet_timeout"] += 1
                        return True
                if (self.schedule is not None and until - time.monotonic() > 1.
                        and self.schedule.yield_to_focus()):
                    return True
                dt = min(.17, until - time.monotonic() - self._accept_budget())
                if dt <= .002 or s.stop():
                    break
                k += 1
                use_chain = plateau is not None and plateau.choose(
                    k, p.lengths[mix], time.monotonic(), dt)
                kind = "pulse" if use_chain else "native"
                style = 18 if use_chain else (12 if k % 6 == 0 else 14)
                layers = dict(p.warm).get(mix) if adaptive and not use_chain else None
                if layers:
                    style = adaptive.choose(style, stats)
                    before = p.lengths[mix]
                if use_chain or layers:
                    started = time.monotonic()
                proposal = search.workers[0].search(
                    items, p.rng.getrandbits(63), style,
                    9 if use_chain else 48, dt, p.cols[mix].poses)
                if layers:
                    pending = layers, before, proposal, style, time.monotonic() - started
                if use_chain:
                    stats["extra_pulse_calls"] += 1
                    stats["extra_pulse_s"] += time.monotonic() - started
            stats["duet_clipped"] += 1
            return True
        except (BrokenPipeError, OSError):
            return False
        finally:
            start = time.monotonic()
            if child.poll() is None:
                child.kill()
                stats["duet_killed"] += 1
                try:
                    child.wait(timeout=max(0., min(.045, deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    # SIGKILL is already sent. Never block the solver if the
                    # kernel delays reaping past the reserved shutdown window.
                    from threading import Thread
                    Thread(target=child.wait, daemon=True).start()
                    stats["duet_reap_pending"] += 1
            if child.returncode is not None:
                stats["duet_reaped"] += 1
            child.stdin.close()
            child.stdout.close()
            stats["duet_shutdown_s"] += time.monotonic() - start

    def play(self,search,mix,duration):
        p=self.p
        s=p.s
        if self.profile:
            deadline = time.monotonic() + min(duration, s.left())
            if s.stop() or deadline - time.monotonic() <= .050 + self._accept_budget():
                p.stats["duet_clipped"] += 1
                return True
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
        if self.profile:
            return self._bounded(search, mix, child, payload, deadline)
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
