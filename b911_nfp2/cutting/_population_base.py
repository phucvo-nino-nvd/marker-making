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
import math
import os
import time

import numpy as np

from . import device
from .native import LIB, native_available

SCALE = 2048


def population_available():
    return native_available() and (LIB / "libpopulation.so").is_file()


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
    def __init__(self, stack, plugin):
        state = stack.enter_context(device.lease(max_util=20))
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


class Population:
    """Search one order. Use one instance per thread and one Native per instance."""
    def __init__(self, native, rows=96, *, batch=None, restart=16, cuda=None):
        self.native = native
        self.rows, self.batch, self.restart = rows, batch, restart
        self.cuda = cuda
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
            self.lib = _library(LIB/"libpopulation.so")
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

    def _available(self):
        if self._accelerator and self._accelerator.busy():
            self.stats["device_busy"] += 1
            self.cooldown = time.monotonic()+10.
            self.release_device()
        return self._accelerator is not None

    @contextmanager
    def _device(self, deadline):
        # Do not risk a cold CUDA driver initialization on short web budgets.
        eligible = self.cuda is not False and device.configured()
        plugin = LIB/"libpopulation_cuda.so"
        if (not self._accelerator and eligible and plugin.is_file() and
                self.cooldown <= time.monotonic() < deadline and
                (self.cuda is True or self._groups or deadline-time.monotonic() >= 2.)):
            with ExitStack() as stack:
                try:
                    self._accelerator = _Accelerator(stack, plugin)
                    self.stats["acquired"] += 1
                except (device.DeviceUnavailable, OSError, AttributeError):
                    self.cooldown = time.monotonic()+10.
                    self.stats["device_unavailable"] += 1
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
                    return None
                self.stats["profiles"] = code
                state.ready = True
            with self._device(deadline) as gpu:
                return self._search(state, deadline, initial, generations, gpu)
        except (ValueError, OverflowError, IndexError):
            self.stats["failed"] += 1
            return None
        finally:
            self.stats["seconds"] += time.monotonic()-start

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
            count = self.batch or (512 if gpu[0] else cpu_batch)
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
            if not gpu[0]:
                dt = (time.monotonic()-start)/count
                state.seconds_per_layout = .65*(state.seconds_per_layout or dt)+.35*dt
        return state.decode(winner) if winner is not None else None
