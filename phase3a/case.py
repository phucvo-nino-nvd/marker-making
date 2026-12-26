"""One fresh Python process. Track the best *published* triple at the wall limit."""
import hashlib
import os
from pathlib import Path
import sys
from time import monotonic

import orjson
from concurrent.futures import Future
from order_profile.timing import Timings
from solver.cutting import native, strip
from solver.cutting.population import population_available
from solver.cutting.solver import Session


def write(path, payload):
    tmp = path.with_suffix(".part")
    tmp.write_bytes(payload)
    tmp.replace(path)


def main():
    dest, model, sample, seed, seconds = sys.argv[1:]
    start = float(os.environ["ORDER_PROFILE_REQUEST"])
    dest, seed, seconds = Path(dest), int(seed), int(seconds)
    if not native.native_available() or not population_available() or not strip.available():
        raise RuntimeError("Build libcutting, libpopulation and strip first")
    data = Path("data/orders", sample + ".json").read_bytes()
    request = dict(input=orjson.loads(data), task="order", seed=seed, seconds=seconds,
                   rotation="free", profile_pair=model in ("pair", "combined"),
                   device="gpu" if model.startswith("gpu-") else "cpu")
    timer = Timings()
    timer.install()
    timer._wrap(Future, "result", "Future.result")
    events = []
    checkpoint = payload = None
    first_three = None

    def publish(response):
        nonlocal payload, checkpoint, first_three
        raw = orjson.dumps(response)
        write(dest / "latest.json", raw)
        wall = monotonic() - start
        choices = response["candidates"]
        best = choices[0]["score"]
        event = dict(s=wall, n=len(choices), u=best["utilization_pct"],
                     length_mm=best["length_mm"], area_mm2=best["area_mm2"],
                     fabric_mm2=best["fabric_mm2"])
        events.append(event)
        if len(choices) == 3:
            if first_three is None:
                first_three = wall
            if wall <= seconds:
                checkpoint, payload = event, raw

    def tracked(response):
        timer._call("publish", publish, (response,), {})

    s = Session(request, publish=tracked)
    final = s.run()
    write(dest / "latest.json", orjson.dumps(final))
    end = monotonic()
    if not s.stats["native_calls"]:
        raise RuntimeError("No native geometry work observed")
    if payload is not None:
        write(dest / f"{seconds}.json", payload)
    trace = dict(variant=model, order=sample, seed=seed, budget_s=seconds,
                 input_sha256=hashlib.sha256(data).hexdigest(), rotation="free",
                 device=request["device"], cpu=sorted(os.sched_getaffinity(0)),
                 startup_s=s.start-start, first3_wall_s=first_three, last_write_s=end-start,
                 events=events, stats=dict(s.stats), timing=timer.report(),
                 warnings=final["warnings"], checkpoints={str(seconds):checkpoint} if checkpoint else {})
    write(dest / "trace.json", orjson.dumps(trace))


if __name__ == "__main__":
    main()
