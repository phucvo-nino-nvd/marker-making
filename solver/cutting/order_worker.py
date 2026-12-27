"""One isolated half of a CPU order. Both children receive the same monotonic deadline."""
import os
from pathlib import Path
import sys
from time import monotonic

import orjson


def save(path, value):
    tmp = path.with_suffix(".part")
    tmp.write_bytes(orjson.dumps(value))
    tmp.replace(path)


def b911(folder, start, budget):
    # The archived planner imports final_checker and cutting as top-level modules.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "b911_nfp2"))
    from cutting.solver import Session

    session = Session(dict(input=orjson.loads((folder / "input.json").read_bytes()),
                           seed=911, device="cpu", task="order", rotation="free",
                           seconds=budget - min(1.5, budget * .15)), start=start)
    last = -1

    def publish(response):
        nonlocal last
        item = response["candidates"][response["best"]]
        if item["score"]["utilization_pct"] > last:
            save(folder / "b911.json", item["result"])
            last = item["score"]["utilization_pct"]

    session.publish = publish
    publish(session.run())
    save(folder / "b911-stats.json", dict(session.stats))


def rust(folder, start, budget, cpus, seed):
    import bench
    from perf.gap import require_gap

    require_gap(bench.binary, 0)
    bench.home = folder
    bench.solve(folder / "input.json", cpus, start=start, budget=budget, seed=seed)
    (folder / "input/result.json").replace(folder / "rustification.json")


if __name__ == "__main__":
    name, directory, origin, seconds, seed = sys.argv[1:]
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) != 16 or monotonic() >= float(origin) + float(seconds):
        raise RuntimeError("Expected 16 dedicated cores and an active order")
    if name == "b911":
        b911(Path(directory), float(origin), float(seconds))
    elif name == "rustification":
        rust(Path(directory), float(origin), float(seconds), cpus, int(seed))
    else:
        raise ValueError(name)
