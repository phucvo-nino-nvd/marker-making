"""One new 4E order. Same planner, checkpoint writer and cold clock as 3B."""
from collections import Counter
from contextlib import contextmanager
import ctypes as ct
import os
from pathlib import Path
import sys
from time import monotonic

from .audit import MODES, FIELDS, summarize
from .build import PLUGIN, validate
from .gate import Gate


def install_native(native, gate, threshold):
    # Install before explore imports Native. Capture both worker tables until
    # the last search has completed and the independent counters can be read.
    workers = []
    lib = native.library(native.LIB)
    enable = lib.iu_4e_grant
    enable.argtypes, enable.restype = [ct.c_void_p, ct.c_int], None
    read = lib.iu_gpu_stats
    read.argtypes = [ct.c_void_p, ct.POINTER(ct.c_uint64)]
    read.restype = ct.c_int

    class Native(native.Native):
        def __init__(self, order):
            super().__init__(order)
            workers.append(self)

        def search(self, items, seed, style=0, levels=64, seconds=.1, initial=None):
            if style != 14 or initial is None or len(items) < threshold:
                return super().search(items, seed, style, levels, seconds, initial)
            start = monotonic()
            with gate.claim("placement") as granted:
                if granted:
                    enable(self.ptr, 1)
                try:
                    remaining = max(0., seconds-(monotonic()-start))
                    return super().search(items, seed, style, levels, remaining, initial)
                finally:
                    if granted:
                        enable(self.ptr, 0)

    native.Native = Native

    def totals():
        total = Counter(dict.fromkeys(FIELDS, 0))
        for worker in workers:
            buffer = (ct.c_uint64*len(FIELDS))()
            if read(worker.ptr, buffer) != 1:
                raise RuntimeError("Unable to read Placement counters")
            total.update(dict(zip(FIELDS, buffer)))
        return dict(total)
    return totals


def install_population(population, gate, plugin):
    class Population(population.Population):
        @contextmanager
        def _device(self, deadline):
            if self.cuda is False or monotonic() >= deadline or self.cooldown > monotonic():
                yield None, None
                return
            with gate.claim("population") as granted:
                if not granted:
                    yield None, None
                    return
                # Never hold a stream or device allocation between slices.
                try:
                    with super()._device(deadline, plugin=plugin, lease=gate.borrow) as gpu:
                        yield gpu
                finally:
                    self.release_device()

    population.Population = Population


def main():
    mode = os.environ["PHASE4E_GPU"]
    if mode not in MODES or "solver.cutting.native" in sys.modules:
        raise ValueError("Expected a fresh 4E case with an explicit GPU mode")
    gate = Gate()
    directory = Path(os.environ["PHASE4E_GPU_LIB"])
    meta = validate(directory)
    pop = mode in ("population", "both")
    place = mode in ("placement", "both")
    if place:
        os.environ["CUTTING_LIB_DIR"] = str(directory.resolve())
    if pop:
        os.environ.setdefault("IU_CUDA_BATCH", "512")
    from solver.cutting import native, population
    if place:
        counters = install_native(native, gate, meta["min_items"])
    if pop:
        install_population(population, gate, directory/PLUGIN)

    import orjson
    from phase3b.case import main as run, write
    run(gpu_population=pop)
    dest = Path(sys.argv[1])
    trace = orjson.loads((dest/"trace.json").read_bytes())
    placement = counters() if place else dict.fromkeys(FIELDS, 0)
    dispatch = summarize(mode, gate.uuid, trace["stats"], placement, gate.report(),
                         meta["min_items"], os.getenv("IU_CUDA_BATCH"))
    trace["gpu4e"] = dispatch
    write(dest/"dispatch.json", orjson.dumps(dispatch))
    write(dest/"trace.json", orjson.dumps(trace))


if __name__ == "__main__":
    main()
