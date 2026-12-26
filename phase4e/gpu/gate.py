"""Short, nonblocking process leases on one explicitly assigned A100."""
from collections import Counter
from contextlib import contextmanager, ExitStack
import ctypes as ct
import os
from pathlib import Path
from threading import Lock
from time import monotonic_ns

from solver.cutting import device


def runtime_uuid():
    # NVML indexes are physical. CUDA numbering is per child process.
    # cuInit enumerates devices before the first allocation in either backend.
    driver = ct.CDLL("libcuda.so.1")
    count, ordinal = ct.c_int(), ct.c_int()
    uuid = (ct.c_ubyte * 16)()
    if (driver.cuInit(0) or driver.cuDeviceGetCount(ct.byref(count))
            or count.value != 1 or driver.cuDeviceGet(ct.byref(ordinal), 0)
            or driver.cuDeviceGetUuid(ct.byref(uuid), ordinal)):
        raise device.DeviceUnavailable("Không xác nhận được một GPU CUDA duy nhất.")
    value = bytes(uuid).hex()
    return "GPU-" + "-".join(value[i:j] for i,j in ((0,8),(8,12),(12,16),(16,20),(20,32)))


class Gate:
    """One flock per process and UUID. At most one call of each kind per window."""
    def __init__(self):
        self.pid = os.getpid()
        self.uuid = device.configured()
        self.root = os.getenv("IU_CUDA_GATES", "")
        self.lock = Lock()
        self.stats = Counter(acquired=0, busy=0, shared=0, probe_s=0., population=0,
                             placement=0, tries_population=0, tries_placement=0, skipped=0)
        self.windows = []
        self.active = set()
        self.seen = set()
        self.state = self.identity = None
        self.owner = None
        self.retry_ns = 0
        self.last_reason = None
        self.disabled = not (self.uuid and Path(self.root).is_absolute())

    def valid(self):
        return (not self.disabled and os.getpid() == self.pid and self.uuid == device.configured()
                and self.root == os.getenv("IU_CUDA_GATES"))

    def _open(self):
        start = monotonic_ns()
        try:
            with ExitStack() as stack:
                state = stack.enter_context(device.lease(max_util=20))
                self.since = monotonic_ns()
                if self.identity is None:
                    if (state["uuid"] != self.uuid or "A100" not in state["name"]
                            or state["capability"] != "8.0"
                            or state["free_mib"]+state["used_mib"] < 75000
                            or self.uuid != runtime_uuid()):
                        self.disabled = True
                        raise device.DeviceUnavailable("GPU không khớp A100 80 GB hoặc sai UUID.")
                    self.identity = state
                self.state = state
                self.owner = stack.pop_all()
                self.stats["acquired"] += 1
                return True
        except (device.DeviceUnavailable, OSError, AttributeError) as exc:
            self.stats["busy"] += 1
            self.retry_ns = monotonic_ns()+2_000_000
            self.last_reason = str(exc)
            return False
        finally:
            self.stats["probe_s"] += (monotonic_ns()-start)*1e-9

    def _enter(self, kind):
        self.stats["tries_"+kind] += 1
        if not self.lock.acquire(blocking=False):
            self.stats["busy"] += 1
            return False
        try:
            if not self.valid():
                self.stats["skipped"] += 1
                return False
            if self.active:
                # No chain of reentries can hold the lock forever.
                if kind in self.seen:
                    self.stats["busy"] += 1
                    return False
                self.stats["shared"] += 1
            elif monotonic_ns() < self.retry_ns:
                self.stats["busy"] += 1
                return False
            elif not self._open():
                return False
            self.active.add(kind)
            self.seen.add(kind)
            self.stats[kind] += 1
            return True
        finally:
            self.lock.release()

    @contextmanager
    def claim(self, kind):
        granted = self._enter(kind)
        try:
            yield granted
        finally:
            if granted:
                with self.lock:
                    self.active.remove(kind)
                    if not self.active:
                        end = monotonic_ns()
                        self.windows.append([self.since, end])
                        self.seen.clear()
                        self.owner.close()
                        self.owner = self.state = None
                        # Give other orders an opportunity between consecutive slices.
                        self.retry_ns = end+2_000_000

    @contextmanager
    def borrow(self, *, max_util):
        # The outer Population._device call owns a reference until after
        # pop_cuda_destroy. Opening a second flock here would fail on Linux.
        if (not self.valid() or "population" not in self.active
                or self.state["util_pct"] > max_util):
            raise device.DeviceUnavailable("Chưa được cấp khóa GPU.")
        yield self.state

    def report(self):
        if self.active or self.owner:
            raise RuntimeError("GPU lease outlived solver")
        return dict(self.stats, pid=self.pid, identity=self.identity, windows=self.windows,
                    last_reason=self.last_reason, disabled=self.disabled)
