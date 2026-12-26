"""Anytime, one-CPU insertion search with an optional leased CUDA decoder.

Each Population borrows one exclusive Native and its profile cache. Calls on
the same items resume their own archive. The caller checks and checkpoints
returned proposals as with Native.search.
"""
from __future__ import annotations

from collections import Counter, OrderedDict
from contextlib import contextmanager, ExitStack
import ctypes as ct
from functools import lru_cache
import json
import math
import os
import time

import numpy as np

from . import device
from .native import LIB_DIR, native_available

SCALE = 2048
_CUDA_BATCHES = (32, 64, 128, 256, 512, 1024)


def _adaptive_batch(rate, remaining, done):
    """Target at least four updates per slice, at most 25 ms per update."""
    if not rate:
        return 64  # measure a small first generation on each item mix
    if done and remaining < 1.2 * rate * _CUDA_BATCHES[0]:
        return 0
    target = min(.025, .25 * remaining) / rate
    return next((n for n in reversed(_CUDA_BATCHES) if n <= target), _CUDA_BATCHES[0])


def population_available():
    return native_available() and (LIB_DIR / "libpopulation.so").is_file()


@lru_cache(maxsize=2)
def _library(path):
    lib = ct.CDLL(str(path.resolve()))
    p, i, d = ct.c_void_p, ct.c_int, ct.c_double
    lib.pop_create.argtypes = [p, i]
    lib.pop_create.restype = p
    lib.pop_destroy.argtypes = [p]
    lib.pop_destroy.restype = None
    lib.pop_prepare.argtypes = [p, i, p, p, d]
    lib.pop_prepare.restype = i
    lib.pop_batch.argtypes = [p, i, i, i, p, p, p, p, p, p]
    lib.pop_batch.restype = i
    return lib


@lru_cache(maxsize=2)
def _plugin(path):
    lib = ct.CDLL(str(path.resolve()))
    lib.pop_cuda_create.argtypes = [ct.c_char_p]
    lib.pop_cuda_create.restype = ct.c_void_p
    lib.pop_cuda_destroy.argtypes = [ct.c_void_p]
    lib.pop_cuda_destroy.restype = None
    lib.pop_cuda_refresh.argtypes = [ct.c_void_p]
    lib.pop_cuda_refresh.restype = None
    return lib


class _Activity(ct.Structure):
    _fields_ = [("pid",ct.c_uint),("stamp",ct.c_uint64),("sm",ct.c_uint),
                ("mem",ct.c_uint),("enc",ct.c_uint),("dec",ct.c_uint)]


class _Accelerator:
    """One lease, one low priority stream and the device copy of the grid."""
    def __init__(self, stack, plugin, *, lease=None):
        state = stack.enter_context((lease or device.lease)(max_util=20))
        self.uuid = state["uuid"]
        self.pid = os.getpid()
        self.lib, self.gpu, _ = device._identity(self.pid, self.uuid)
        self.samples = (_Activity*256)()
        self.stamp = time.time_ns()//1000
        self.next_probe = 0.
        self.profiles = 0
        self.mod = _plugin(plugin)
        self.handle = self.mod.pop_cuda_create(self.uuid.encode())
        if not self.handle:
            raise device.DeviceUnavailable("Không mở được CUDA.")
        stack.callback(self.mod.pop_cuda_destroy, self.handle)
        self.stack = stack.pop_all()

    def busy(self):
        now = time.monotonic()
        if now < self.next_probe:
            return False
        self.next_probe = now+.4
        if os.getpid() != self.pid or device.configured() != self.uuid:
            return True
        n = ct.c_uint(len(self.samples))
        try:
            rc = self.lib.nvmlDeviceGetProcessUtilization(
                self.gpu, self.samples, ct.byref(n), ct.c_uint64(self.stamp))
        except (AttributeError, OSError):
            return True
        if rc == 6:  # NVML_ERROR_NOT_FOUND, no new sample in this interval.
            return False
        if rc:
            return True
        for item in self.samples[:n.value]:
            self.stamp = max(self.stamp, item.stamp)
            if item.pid != self.pid and item.sm >= 20:
                return True
        return False

    def launch(self, profiles):
        if profiles != self.profiles:
            self.mod.pop_cuda_refresh(self.handle)
            self.profiles = profiles
        return self.handle, self.mod.pop_cuda_batch


class _Island:
    def __init__(self, order, items, rows, seed):
        self.n = len(items)
        self.rotation = order.rotation
        self.pitch = order.width / rows
        self.ids = np.asarray([it.shape for it in items], dtype=np.int32)
        self.angles = np.asarray([it.angle for it in items], dtype=np.int32)
        self.groups = np.unique([it.set_id for it in items], return_inverse=True)[1]
        self.sets = int(self.groups.max()) + 1
        if not np.isin(self.angles, (-1, 0, 180)).all():
            raise ValueError("Unsupported angle")
        if order.rotation == "set":
            for group in range(self.sets):
                mask = self.groups == group
                pinned = np.unique(self.angles[mask & (self.angles >= 0)])
                if len(pinned) > 1:
                    raise ValueError("Inconsistent angles")
                if len(pinned):
                    self.angles[mask] = pinned[0]
        if order.rotation == "fixed":
            if np.any(self.angles == 180):
                raise ValueError("Illegal half turn")
            self.angles[:] = 0
        self.angles[self.angles == 180] = 1
        self.both = bool(order.rotation == "free" and np.any(self.angles < 0))
        shapes = [order.shapes[i] for i in self.ids]
        self.widths = np.asarray([p.width for p in shapes], dtype=np.float64)
        heights = np.asarray([p.height for p in shapes], dtype=np.float64)
        areas = np.asarray([p.area for p in shapes], dtype=np.float64)
        self.log_area = np.log(areas)
        self.log_box = np.log(self.widths*heights / areas)
        self.ratio = np.log(self.widths / heights)
        self.rng = np.random.default_rng(seed)
        self.archive = None
        self.best = self.local = math.inf
        self.winner = None
        self.generation = self.stall = self.restarts = 0
        self.seconds_per_layout = 0.0
        self.cuda_rate = 0.0
        self.ready = False

    def random(self, count):
        rng, shape = self.rng, (count, self.n)
        alpha = rng.uniform(-.3, 1.2, (count, 1))
        beta = rng.uniform(-.45, .45, (count, 1))
        noise = rng.uniform(.02, .76, (count, 1))*rng.uniform(-1, 1, shape)
        priorities = self.log_area + alpha*self.log_box + beta*self.ratio + noise
        pitch = rng.uniform(-.22, .22, count)*rng.uniform(.05, 1., count)
        if self.rotation == "set":
            reverse = rng.integers(2, size=(count, self.sets))[:, self.groups]
        else:
            reverse = rng.integers(2, size=shape)
        if not self.generation and count >= 4:
            area, box = self.log_area, self.log_area+self.log_box
            priorities[:4] = area, box, area, box
            pitch[:4] = 1e-5, .018, -.02, -.10
            reverse[0] = self.groups % 2
        seq = np.argsort(-priorities, axis=1, kind="stable")
        flags = np.where(self.angles >= 0, self.angles, reverse+2*int(self.both))
        encoded = 4*seq + np.take_along_axis(flags, seq, axis=1)
        return encoded.astype(np.int32), np.rint(pitch*self.pitch*SCALE).astype(np.int32)

    def warm(self, seq, pitch, initial):
        # Inject construction orders informed by existing geometry. No
        # unverified coordinates enter the archive or the returned solution.
        p = np.asarray(initial, dtype=np.float64)
        if (p.shape != (self.n, 3) or not np.isfinite(p).all() or
                not np.isin(p[:,2], (0, 180)).all()):
            return
        angle = np.where(self.angles >= 0, self.angles, p[:,2] == 180)
        if self.rotation == "set":
            for g in range(self.sets):
                mask = self.groups == g
                angle[mask] = angle[mask][0]
        for k in range(min(len(seq)//3, 4)):
            key = p[:,0] + (k%2)*.45*self.widths + (1-2*(k//2))*.05*p[:,1]
            perm = np.argsort(key, kind="stable")
            flags = angle.copy()
            if k%2 and self.both:
                flags[self.angles < 0] |= 2
            seq[-1-k] = 4*perm + flags[perm]
            pitch[-1-k] = (1-2*(k//2))*round(.04*self.pitch*SCALE)

    def offspring(self, seq, pitch):
        pool, slopes, xs, lengths = self.archive
        rng, n = self.rng, self.n
        count = int(len(seq)*(.85 if self.stall < 7 else .65))
        if count < 1:
            return 0
        parents = (rng.random(count)**2.5 * len(pool)).astype(np.intp)
        raw = pool[parents].copy()
        rows = np.arange(count)
        keys = np.broadcast_to(np.arange(n, dtype=float), (count,n)).copy()
        i = (rng.random(count)**1.25*n).astype(np.intp)
        radius = np.maximum(2, rng.random(count)**2*.6*n)
        j = np.clip(i+np.rint((rng.random(count)*2-1)*radius).astype(np.intp), 0, n-1)
        j = np.where(i==j, (i+1)%n, j)
        roll = rng.random(count)
        swap = roll < .30
        keys[rows[swap],i[swap]] = j[swap]
        keys[rows[swap],j[swap]] = i[swap]
        move = (roll >= .30) & (roll < .64)
        keys[rows[move],i[move]] = j[move]+np.sign(j[move]-i[move])*.5
        # Repack the right end after preserving a partial left-hand layout.
        tail = rows[(roll >= .64) & (roll < .85)]
        if len(tail):
            selected = parents[tail]
            coords = np.take_along_axis(xs[selected], raw[tail]>>2, axis=1)
            split = lengths[selected,None]*SCALE*rng.uniform(.4, .92, (len(tail),1))
            keys[tail] += (coords >= split)*rng.uniform(.85*n, 1.15*n, coords.shape)
        cross = rows[roll >= .85]
        if len(cross):
            other = pool[rng.integers(len(pool), size=len(cross))]
            rank = np.argsort(other>>2, axis=1)
            target = np.take_along_axis(rank, raw[cross]>>2, axis=1)
            keys[cross] += (target-keys[cross])*rng.uniform(.09, .58, (len(cross),1))
        ids = raw>>2
        movable = self.angles[ids] < 0
        if self.rotation == "set":
            flip = rng.random((count,self.sets)) < .12
            raw ^= (flip[rows[:,None],self.groups[ids]] & movable).astype(np.int32)
        elif self.both:
            raw ^= (movable & (rng.random(raw.shape) < .035)).astype(np.int32)
            raw ^= 2*(movable & (rng.random(raw.shape) < .012)).astype(np.int32)
        perm = np.argsort(keys, axis=1, kind="stable")
        seq[:count] = np.take_along_axis(raw, perm, axis=1)
        tune = rng.random(count)
        shift = rng.normal(size=count)*rng.uniform(0., .035, count)*self.pitch*SCALE
        result = slopes[parents] + np.where(tune < .53, np.rint(shift), 0)
        pitch[:count] = np.clip(np.where(tune > .96, -result, result), -1000000, 1000000)
        return count

    def observe(self, seq, pitch, poses, children, restart):
        lengths = np.max(poses[:,:,0]/SCALE + self.widths, axis=1)
        index = np.argmin(lengths)
        length = float(lengths[index])
        self.generation += 1
        if length < self.best:
            self.best, self.winner = length, poses[index].copy()
        current = (seq, pitch, poses[:,:,0], lengths)
        if length < self.local-1e-7:
            self.local, self.stall = length, 0
        else:
            self.stall += 1
        if self.stall >= restart:
            # Restart with genuine immigrants, never copies of the old winner.
            self.archive = None
            current = tuple(v[children:] for v in current)
            self.local, self.stall = current[-1].min(), 0
            self.restarts += 1
        if self.archive is not None:
            current = tuple(np.concatenate([a,b]) for a,b in zip(self.archive,current))
        rank = np.argsort(current[-1], kind="stable")
        _, unique = np.unique(np.floor(current[-1][rank]*4), return_index=True)
        keep = rank[np.sort(unique)[:max(4,min(len(seq)//3,128))]]
        self.archive = tuple(v[keep] for v in current)
        return length, poses[index]

    def decode(self, poses):
        return [(x/SCALE,(q>>1)*self.pitch,(q&1)*180) for x,q in poses.tolist()]


class _BasePopulation:
    """Search one order. Use one instance per thread and one Native per instance."""
    def __init__(self, native, rows=96, *, batch=None, restart=16, cuda=None):
        self.native = native
        self.rows, self.batch, self.restart = rows, batch, restart
        self.cuda = cuda
        # Explicit constructor overrides still apply on both backends. Environment
        # overrides only change successfully leased CUDA searches.
        mode = os.getenv("IU_CUDA_BATCH")
        self._trace_path = os.getenv("IU_CUDA_TRACE")
        self._measure_cuda = bool(mode or self._trace_path)
        self._cuda_batch = (mode if mode == "adaptive" else
                            next((n for n in _CUDA_BATCHES if str(n) == mode), 512))
        self.stats = Counter()
        self.states = OrderedDict()
        self.ptr = None
        self.cooldown = 0.
        self._accelerator = None
        self._groups = 0
        if batch is not None and not 1 <= batch <= 4096:
            raise ValueError("Invalid batch size")
        if not 32 <= rows <= 512 or rows%32 or restart<1:
            raise ValueError("Invalid grid or restart interval")
        if population_available():
            self.lib = _library(LIB_DIR/"libpopulation.so")
            self.ptr = self.lib.pop_create(native.ptr, rows)

    def close(self):
        self.release_device()
        if self.ptr:
            self.lib.pop_destroy(self.ptr)
            self.ptr = None
        self.states.clear()

    def __del__(self):
        if getattr(self, "ptr", None):
            self.close()

    @contextmanager
    def accelerated(self):
        """Keep a lease for consecutive searches only. CPU fallback is automatic."""
        self._groups += 1
        try:
            yield self
        finally:
            self._groups -= 1
            if not self._groups:
                self.release_device()

    def release_device(self):
        if self._accelerator is not None:
            session, self._accelerator = self._accelerator, None
            session.stack.close()
            self.stats["released"] += 1

    def _trace(self, event, **fields):
        try:
            with open(self._trace_path, "a", encoding="utf-8") as stream:
                stream.write(json.dumps(dict(event=event, call=self.stats["calls"],
                                             mode=self.batch or self._cuda_batch, **fields)) + "\n")
        except (OSError, ValueError):
            # A failed diagnostic sink must not invalidate a proposal.
            self._trace_path = None
            self.stats["cuda_trace_errors"] += 1

    def _batch_size(self, state, remaining, done):
        mode = self.batch or self._cuda_batch
        return _adaptive_batch(state.cuda_rate, remaining, done) if mode == "adaptive" else mode

    def _cuda_done(self, state, start, deadline, batch, layouts, length):
        end = time.monotonic()
        elapsed = end - start
        if not self.batch and self._cuda_batch == "adaptive":
            # Include generation, crossover, optional repairs and selection.
            # Divide by the number of primary proposals to price the next call.
            rate = elapsed / batch
            state.cuda_rate = .6 * (state.cuda_rate or rate) + .4 * rate
        overrun = max(0., end-deadline)
        self.stats["cuda_launches"] += 1
        self.stats["cuda_batch_s"] += elapsed
        self.stats["cuda_max_overrun_s"] = max(self.stats["cuda_max_overrun_s"], overrun)
        if self._trace_path:
            self._trace("batch", n=state.n, rows=self.rows, batch=batch, layouts=layouts,
                        batch_s=elapsed, call_s=end-self._call_start, overrun_s=overrun,
                        length_mm=float(length))

    def _available(self):
        if self._accelerator and self._accelerator.busy():
            self.stats["device_busy"] += 1
            if self._trace_path:
                self._trace("fallback", reason="device_busy")
            self.cooldown = time.monotonic()+10.
            self.release_device()
        return self._accelerator is not None

    @contextmanager
    def _device(self, deadline, *, plugin=None, lease=None):
        # Do not risk a cold CUDA driver initialization on short web budgets.
        eligible = self.cuda is not False and device.configured()
        plugin = plugin or LIB_DIR/"libpopulation_cuda.so"
        if (not self._accelerator and eligible and plugin.is_file() and
                self.cooldown <= time.monotonic() < deadline and
                (self.cuda is True or self._groups or deadline-time.monotonic() >= 2.)):
            with ExitStack() as stack:
                try:
                    self._accelerator = _Accelerator(stack, plugin, lease=lease)
                    self.stats["acquired"] += 1
                except (device.DeviceUnavailable, OSError, AttributeError) as exc:
                    self.cooldown = time.monotonic()+10.
                    self.stats["device_unavailable"] += 1
                    if self._trace_path:
                        self._trace("fallback", reason="device_unavailable", detail=str(exc))
        elif self._trace_path and not self._accelerator:
            reason = ("disabled" if self.cuda is False else "unconfigured" if not eligible
                      else "plugin_missing" if not plugin.is_file()
                      else "cooldown" if time.monotonic() < self.cooldown else "short_budget")
            self._trace("fallback", reason=reason)
        try:
            if self._available():
                yield self._accelerator.launch(self.stats["profiles"])
            else:
                yield None, None
        finally:
            if not self._groups:
                self.release_device()

    def best(self, items):
        state = self.states.get(tuple(items))
        return state.decode(state.winner) if state and state.winner is not None else None

    def search(self, items, seed, seconds=.25, initial=None, *, generations=None):
        """Return the best proposal of this call. generations overrides seconds."""
        start = time.monotonic()
        deadline = math.inf if generations is not None else start+max(0., seconds)
        items = tuple(items)
        if (not self.ptr or not 1 <= len(items) <= 768 or any(t.lock is not None for t in items)
                or deadline <= start or (generations is not None and generations < 1)):
            return None
        self.stats["calls"] += 1
        self._call_start = start
        try:
            if items not in self.states:
                state = _Island(self.native.order, items, self.rows, seed)
                self.states[items] = state
                if len(self.states) > 64:
                    self.states.popitem(last=False)
            self.states.move_to_end(items)
            state = self.states[items]
            if not state.ready:
                dt = -1. if generations is not None else max(0., deadline-time.monotonic())
                code = self.lib.pop_prepare(self.ptr, state.n, state.ids.ctypes.data,
                                            state.angles.ctypes.data, dt)
                self.stats["setup_s"] += time.monotonic()-start
                if code <= 0:
                    self.stats["incomplete" if code==0 else "failed"] += 1
                    if self._trace_path:
                        self._trace("fallback", reason="prepare_incomplete" if code==0 else "prepare_failed")
                    return None
                self.stats["profiles"] = code
                state.ready = True
            with self._device(deadline) as gpu:
                return self._search(state, deadline, initial, generations, gpu)
        except (ValueError, OverflowError, IndexError):
            self.stats["failed"] += 1
            return None
        finally:
            end = time.monotonic()
            self.stats["seconds"] += end-start
            if self._trace_path:
                self._trace("search", n=len(items), call_s=end-start, overrun_s=max(0., end-deadline))

    def _search(self, state, deadline, initial, generations, gpu):
        best, winner, done = math.inf, None, 0
        n = state.n
        cpu_batch = max(4,min(40,int(22*(80/n)**2*96/self.rows)))
        while generations is None or done < generations:
            start = time.monotonic()
            if start >= deadline:
                break
            if gpu[0] and not self._available():
                gpu = (None,None)
            count = self._batch_size(state, deadline-start, done) if gpu[0] else self.batch or cpu_batch
            if not count:
                break
            if not gpu[0] and generations is None:
                estimate = state.seconds_per_layout or (.0017*(n/80)**2*self.rows/96)
                remaining = int((deadline-start)/max(estimate,1e-6))
                if remaining < 1 and done:
                    break
                count = max(1,min(remaining,count))
            seq, pitch = state.random(count)
            children = state.offspring(seq,pitch) if state.archive is not None else 0
            if not done and initial is not None:
                state.warm(seq,pitch,initial)
            poses = np.empty((count,n,2), dtype=np.int32)
            ok = self.lib.pop_batch(self.ptr, n, count, state.both, state.ids.ctypes.data,
                                    seq.ctypes.data,pitch.ctypes.data,poses.ctypes.data,*gpu)
            if ok != 1:
                if gpu[0]:
                    self.stats["cuda_failure"] += 1
                    if self._trace_path:
                        self._trace("fallback", reason="cuda_failure", batch=count)
                    self.cooldown = time.monotonic()+30.
                    self.release_device()
                    gpu = (None,None)
                    continue
                self.stats["failed"] += 1
                break
            before = state.restarts
            length, candidate = state.observe(seq,pitch,poses,children,self.restart)
            if length < best:
                best, winner = length, candidate.copy()
            done += 1
            self.stats["generations"] += 1
            self.stats["restarts"] += state.restarts-before
            self.stats["cuda_layouts" if gpu[0] else "cpu_layouts"] += count
            if gpu[0] and self._measure_cuda:
                self._cuda_done(state, start, deadline, count, count, length)
            if not gpu[0]:
                dt = (time.monotonic()-start)/count
                state.seconds_per_layout = .65*(state.seconds_per_layout or dt)+.35*dt
        return state.decode(winner) if winner is not None else None


class Fragments:
    def __init__(self,state,order,seed):
        self.rng=np.random.default_rng(np.random.SeedSequence([seed,181]))
        self.width=order.width
        self.heights=np.array([order.shapes[j].height for j in state.ids])
        self.store=None
        self.epoch=0
        self.best=np.inf
        self.age=0

    def observe(self,state,poses,children):
        lengths=np.max(poses[:,:,0]/SCALE+state.widths,axis=1)
        if lengths.min()<self.best-1e-7:
            self.best=lengths.min()
            self.age=0
        else:
            self.age+=1
        if self.age>=58:
            self.store=None
            self.epoch+=1
            self.age=0
            poses,lengths=poses[children:],lengths[children:]
            self.best=lengths.min()
        if self.store is not None:
            poses=np.concatenate([poses,self.store[0]])
            lengths=np.concatenate([lengths,self.store[1]])
        rank=np.argsort(lengths,kind="stable")
        _,indices=np.unique(np.floor(lengths[rank]*2),return_index=True)
        selected=rank[np.sort(indices)[:max(6,min(len(poses)//3,96))]]
        self.store=poses[selected],lengths[selected]

    def apply(self,state,seq,pitch,poses,children,fraction):
        frozen=np.zeros(len(seq),dtype=np.int32)
        if not children or self.store is None:
            return frozen
        rng=self.rng
        k=min(children,max(1,round(children*fraction)))
        # Use random lanes from the ordinary search's offspring. Leave its
        # immigrant lanes unchanged to preserve structural restarts.
        lanes=rng.choice(children,k,replace=False)
        archive,lengths=self.store
        index=np.floor(rng.random(k)**2.1*len(archive)).astype(np.intp)
        anchor=archive[index]
        x=anchor[:,:,0]/SCALE
        y=(anchor[:,:,1]>>1)*state.pitch
        angle=anchor[:,:,1]&1
        end=x+state.widths
        width=lengths[index,None]
        center=y+.5*self.heights
        # Cut a vertical or oblique front. Other lanes remove a spatial
        # neighbourhood near the current rightmost piece and rebuild it.
        front=rng.uniform(.36,.96,(k,1))*width
        keep=(x+state.widths*rng.random((k,1))
              +rng.uniform(-.35,.35,(k,1))*(center-self.width/2)<front)
        patch=rng.random(k)<.44
        if patch.any():
            rows=np.flatnonzero(patch)
            critical=np.argmax(end[rows],axis=1)
            cx=x[rows,critical]+state.widths[critical]*.32
            cy=center[rows,critical]
            dx=(x[rows]+.5*state.widths-cx[:,None])/width[rows]
            dy=(center[rows]-cy[:,None])/self.width
            reach=rng.uniform(.16,.5,(len(rows),1))
            keep[rows]=(dx*dx+dy*dy*.32>reach*reach)
        # Keeping any piece reaching the old length would preclude improvement.
        keep &= (end<width-.1)
        frozen[lanes]=keep.sum(axis=1)
        donor=seq[lanes]
        rank=np.argsort(donor>>2,axis=1)
        flags=np.take_along_axis(donor&3,rank,axis=1)
        if state.rotation=="set":
            # A member later reinserted can belong to an already anchored set.
            flags=angle.copy()
        else:
            inherited=angle+2*((state.angles<0)&state.both).astype(np.int32)
            flags=np.where(keep,inherited,flags)
        # Scatter donor identities in the inherited frame. Stable sorting
        # puts the inherited fragment first in ascending x, then the donor.
        order=np.argsort(np.where(keep,x,width+rank+1),axis=1,kind="stable")
        seq[lanes]=4*order+np.take_along_axis(flags,order,axis=1)
        poses[lanes]=anchor
        return frozen


@lru_cache(maxsize=1)
def _decoder():
    p,i=ct.c_void_p,ct.c_int
    lib=ct.CDLL(str(LIB_DIR/"libpopulation.so"))
    lib.repair_batch.argtypes=[p,i,i,i,p,p,p,p,p]
    lib.repair_batch.restype=i
    lib.repair_launch.argtypes=lib.repair_batch.argtypes+[p,p]
    lib.repair_launch.restype=i
    return lib


class Population(_BasePopulation):
    """Maintain an independent repair archive beside the original island."""
    def __init__(self,*args,fraction=.5,**kw):
        if population_available():
            # Detect an older library before the first parallel batch. The
            # outer portfolio falls back to the native lane on load failure.
            _decoder()
        super().__init__(*args,**kw)
        self.fraction=fraction

    def search(self,items,seed,seconds=.25,initial=None,*,generations=None):
        self.seed=seed
        return super().search(items,seed,seconds,initial,generations=generations)

    def best(self,items):
        state=self.states.get(tuple(items))
        if state is not None and hasattr(state,"spatial_winner"):
            return state.decode(state.spatial_winner)
        return super().best(items)

    def _generation(self,state,batch,initial,gpu):
        if not hasattr(state,"fragments"):
            state.fragments=Fragments(state,self.native.order,self.seed)
            state.spatial_best=np.inf
            state.repair_due=True
        # Keep the original search stream independent of fragment repairs.
        seq,pitch=state.random(batch)
        children=state.offspring(seq,pitch) if state.archive is not None else 0
        if initial is not None:
            state.warm(seq,pitch,initial)
        m=0
        # Probe a spatial alternative right after base improvements and while
        # they are scarce. Raw archive selection never consumes these genes.
        if children and (state.repair_due or state.stall>=3 or state.generation%3==0):
            m=min(4096-batch,children,max(1,round(children*self.fraction)))
        count=batch+m
        poses=np.zeros((count,state.n,2),dtype=np.int32)
        frozen=np.zeros(count,dtype=np.int32)
        if m:
            sample=state.fragments.rng.choice(children,m,replace=False)
            seq=np.concatenate([seq,seq[sample]])
            pitch=np.concatenate([pitch,pitch[sample]])
            frozen[batch:]=state.fragments.apply(state,seq[batch:],pitch[batch:],poses[batch:],m,1.)
        args=(self.ptr,state.n,count,state.both,state.ids.ctypes.data,seq.ctypes.data,
              pitch.ctypes.data,poses.ctypes.data,frozen.ctypes.data)
        if gpu[0]:
            ok=_decoder().repair_launch(*args,gpu[0],self._accelerator.mod.pop_cuda_repair)
        else:
            ok=_decoder().repair_batch(*args)
        if ok!=1:
            return None
        prev,epochs=state.best,state.restarts
        length,winner=state.observe(seq[:batch],pitch[:batch],poses[:batch],children,self.restart)
        state.repair_due=state.best<prev
        state.fragments.observe(state,poses,children)
        if m:
            lengths=np.max(poses[batch:,:,0]/SCALE+state.widths,axis=1)
            index=int(np.argmin(lengths))
            if lengths[index] < length:
                length,winner=lengths[index],poses[batch+index]
                self.stats["anchored_wins"]+=1
                if length<state.spatial_best:
                    self.stats["anchored_new_best"]+=1
                    state.repair_due=True
        if length<state.spatial_best:
            state.spatial_best=length
            state.spatial_winner=winner.copy()
        self.stats["generations"]+=1
        self.stats["restarts"]+=state.restarts-epochs
        self.stats["cuda_layouts" if gpu[0] else "cpu_layouts"]+=count
        self.stats["anchored_layouts"]+=int(np.count_nonzero(frozen))
        self.stats["inherited_items"]+=int(frozen.sum())
        return length,winner

    def _search(self,state,deadline,initial,generations,gpu):
        winner,best,done=None,math.inf,0
        cpu_batch=max(4,min(40,int(22*(80/state.n)**2*96/self.rows)))
        if gpu[0] and not hasattr(self._accelerator.mod,"pop_cuda_repair"):
            return super()._search(state,deadline,initial,generations,gpu)
        while generations is None or done<generations:
            t=time.monotonic()
            if t>=deadline:
                break
            if gpu[0] and not self._available():
                gpu=(None,None)
            batch=self._batch_size(state,deadline-t,done) if gpu[0] else self.batch or cpu_batch
            if not batch:
                break
            if not gpu[0] and generations is None:
                estimate=state.seconds_per_layout or (.0017*(state.n/80)**2*self.rows/96)
                remaining=int((deadline-t)/max(estimate,1e-6))
                if remaining<1 and done:
                    break
                batch=max(1,min(batch,remaining))
            if gpu[0] and self._measure_cuda:
                before=self.stats["cuda_layouts"]
            proposal=self._generation(state,batch,initial if not done else None,gpu)
            if proposal is None:
                if gpu[0]:
                    self.stats["cuda_failure"]+=1
                    if self._trace_path:
                        self._trace("fallback", reason="cuda_failure", batch=batch)
                    self.cooldown=time.monotonic()+30.
                    self.release_device()
                    gpu=(None,None)
                    continue
                self.stats["failed"]+=1
                break
            length,candidate=proposal
            if length<best:
                winner,best=candidate.copy(),length
            done+=1
            if gpu[0] and self._measure_cuda:
                self._cuda_done(state,t,deadline,batch,self.stats["cuda_layouts"]-before,length)
            if not gpu[0]:
                dt=(time.monotonic()-t)/batch
                state.seconds_per_layout=.65*(state.seconds_per_layout or dt)+.35*dt
        return state.decode(winner) if winner is not None else None
