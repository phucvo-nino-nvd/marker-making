"""One CPU order. Match 3A publication and external timing semantics."""
from concurrent.futures import Future
import hashlib
import os
from pathlib import Path
import resource
import sys
from time import monotonic

import orjson

from order_profile.timing import Timings
from phase3a.case import write
from phase3c import MODES, flags as cpu_flags
from solver.cutting import native, strip
from solver.cutting.population import population_available
from solver.cutting.solver import Session


def main(*, gpu_population=False):
    dest, model, sample, seed, seconds = sys.argv[1:]
    dest, seed, seconds = Path(dest), int(seed), int(seconds)
    start = float(os.environ["ORDER_PROFILE_REQUEST"])
    if not native.native_available() or not population_available() or not strip.available():
        raise RuntimeError("Missing CPU kernels or strip")
    extended = model not in ("pair","duet","check","both")+MODES
    if extended:
        from solver.cutting.search4 import MODES as RESEARCH
        if model not in RESEARCH:
            raise ValueError(model)
    data = Path("data/orders", sample + ".json").read_bytes()
    flags = dict(profile_pair=True,profile_duet=model in ("duet","both"),
                 profile_check=model in ("check","both"))
    if model in MODES:
        flags = cpu_flags(model)
    if extended:
        flags = cpu_flags("overlap")
    backend = "gpu" if gpu_population else "cpu"
    req = dict(input=orjson.loads(data),task="order",seed=seed,seconds=seconds,
               rotation="free",device=backend,**flags)
    if extended:
        req["search4"] = model
    timer = Timings()
    timer.install()
    timer._wrap(Future, "result", "Future.result")
    events = []
    saved = point = first = None

    def publish(response):
        nonlocal saved, point, first
        raw = orjson.dumps(response)
        write(dest/"latest.json", raw)
        wall = monotonic()-start
        choices = response["candidates"]
        b = choices[0]["score"]
        e = dict(s=wall,n=len(choices),u=b["utilization_pct"],length_mm=b["length_mm"],
                 area_mm2=b["area_mm2"],fabric_mm2=b["fabric_mm2"])
        events.append(e)
        if len(choices)==3:
            if first is None:
                first = wall
            if wall <= seconds:
                point, saved = e, raw

    def on_response(response):
        timer._call("publish", publish, (response,), {})

    startup = monotonic()-start
    # CPU-03 counts the real request from before process creation. Other
    # arms retain 3A's original session clock and the same external cutoff.
    s = Session(req, publish=on_response, start=start if flags["profile_duet"] else None,
                research_population=gpu_population)
    if model in MODES or extended:
        active = {key: getattr(s, key) if key != "profile_pair" else s.req[key] for key in flags}
        if any(active[k] is not flags[k] for k in flags):
            raise RuntimeError(f"Inactive experiment flags for {model}: {active}")
        flags = active
    if s.search4 != (model if extended else None):
        raise RuntimeError("Search mode mismatch")
    if extended:
        flags["search4"] = s.search4
    s.checker._cache_stats = s.stats
    final = s.run()
    write(dest/"latest.json", orjson.dumps(final))
    end = monotonic()
    if not s.stats["native_calls"] or (not gpu_population and s.stats.get("gpu_layouts")):
        raise RuntimeError("Unexpected backend")
    if saved is not None:
        write(dest/f"{seconds}.json", saved)
    tr = dict(variant=model,order=sample,seed=seed,budget_s=seconds,**flags,
              input_sha256=hashlib.sha256(data).hexdigest(),rotation="free",device=backend,
              cpu=sorted(os.sched_getaffinity(0)),startup_s=startup,solver_start_s=s.start-start,
              solver_deadline_s=s.deadline-start,first3_wall_s=first,last_write_s=end-start,
              events=events,stats=dict(s.stats),timing=timer.report(),
              cache={k:s.stats["check_cache_"+k] for k in ("hits","misses","evictions","oversize")},
              max_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
              warnings=final["warnings"],checkpoints={str(seconds):point} if point else {})
    write(dest/"trace.json",orjson.dumps(tr))


if __name__=="__main__":
    main()
