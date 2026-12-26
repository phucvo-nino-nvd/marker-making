"""Paired, warm single-marker probe of the population decoder on the local 4050.

Run from the project root with python -m phase3a.gpu_probe --out runs/probe.
Set the normal IU_CUDA, IU_CUDA_UUID, CUDA_VISIBLE_DEVICES and IU_CUDA_GATES
first. This does not authorize a GPU or alter the production lease checks.
"""
import argparse
import ctypes as ct
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import time

from solver.cutting import device
from solver.cutting.checker import Checker
from solver.cutting.model import Order, by_size
from solver.cutting.native import Native
from solver.cutting.population import Population, _CUDA_BATCHES


def preflight():
    uuid = device.configured()
    if not uuid:
        raise RuntimeError("Configure an authorized full GPU UUID and shared gates first")
    lib, gpu, info = device._identity(os.getpid(), uuid)
    if info["name"] != "NVIDIA GeForce RTX 4050 Laptop GPU" or info["capability"] != "8.9":
        raise RuntimeError(f"Unexpected device: {info}")
    # The preceding probe may still be included in the utilization sample.
    for _ in range(10):
        temp = ct.c_uint()
        device._check(lib.nvmlDeviceGetTemperature(gpu, 0, ct.byref(temp)))
        state = device.verify(uuid)
        state.pop("uuid", None)
        if temp.value >= 75 or state["free_mib"] < 2048:
            raise RuntimeError(f"GPU hot or low on memory: {temp.value} C, {state}")
        if state["util_pct"] <= 20:
            return dict(**state, temperature_c=temp.value)
        time.sleep(.2)
    raise RuntimeError("GPU still busy")


class Recorder(Population):
    """Keep incumbents for independent checking outside the timed interval."""

    def _cuda_done(self, state, start, deadline, batch, layouts, length):
        super()._cuda_done(state, start, deadline, batch, layouts, length)
        if not self.improvements or state.spatial_best < self.improvements[-1][1]:
            self.improvements.append((self.stats["cuda_launches"] - 1,
                                      state.spatial_best, state.spatial_winner.copy()))


def trial(out, sample, seed, mode, seconds):
    raw = Path("data/orders", sample + ".json").read_bytes()
    order = Order(json.loads(raw), "free", {})
    mix = tuple(min(1, n) for n in order.demand)
    items = order.items(mix)
    path = out / f"{sample}-{seed}-{mode}.jsonl"
    path.touch(exist_ok=False)
    os.environ.update(IU_CUDA_BATCH=str(mode), IU_CUDA_TRACE=str(path))
    before = preflight()
    pop = Recorder(Native(order), rows=192, cuda=True)
    pop.improvements = []
    try:
        with pop.accelerated():
            # All arms start the timed slice from the exact same 64 proposals,
            # archive and RNG state. Setup and the first host transfer are cold.
            pop.batch = 64
            pop.search(items, seed, generations=1)
            if pop.stats["cuda_launches"] != 1 or pop.stats["cuda_layouts"] != 64:
                raise RuntimeError(f"Warm-up failed: {pop.stats}. See {path}")
            pop.batch = None
            timed_result = pop.search(items, seed, seconds=seconds)
            state = pop.states[items]
    finally:
        pop.close()
    events = [json.loads(line) for line in path.read_text().splitlines()]
    batches = [e for e in events if e["event"] == "batch"]
    searches = [e for e in events if e["event"] == "search"]
    if (len(searches) != 2 or len(batches) < 2 or pop.stats["cpu_layouts"]
            or timed_result is None or pop.stats["failed"] or pop.stats["cuda_trace_errors"]
            or any(e["event"] == "fallback" for e in events)
            or pop.stats["cuda_launches"] != len(batches)
            or pop.stats["cuda_layouts"] != sum(e["layouts"] for e in batches)):
        raise RuntimeError(f"Unexpected fallback or missing telemetry: {pop.stats}. See {path}")
    checker = Checker(order.inp)
    curve = []
    for i, _, winner in pop.improvements:
        t = batches[i]["call_s"] if i else 0.
        if t > seconds:
            break  # an over-budget winner never contributes to timed quality
        result = dict(markers=[dict(marker_id=1, spreads=[1])],
                      placements=order.placements(1, items, state.decode(winner)))
        score = checker.check(result, mix=by_size(mix), rotation="free")
        if not score["valid"]:
            raise RuntimeError(f"Invalid incumbent at {t}: {score['errors']}")
        curve.append(dict(s=t, length_mm=score["length_mm"], utilization_pct=score["utilization_pct"]))
    timed = batches[1:]
    return dict(order=sample, seed=seed, mode=mode, seconds=seconds, n=len(items), rows=192,
                input_sha256=sha256(raw).hexdigest(), mix=by_size(mix), trace=path.name,
                before=before, warmup_s=searches[0]["call_s"], wall_s=searches[1]["call_s"],
                overrun_s=searches[1]["overrun_s"], launches=len(timed),
                layouts=sum(e["layouts"] for e in timed),
                layouts_in_time=sum(e["layouts"] for e in timed if e["call_s"] <= seconds),
                batch_sizes=sorted({e["batch"] for e in timed}), curve=curve)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--orders", nargs="+", default=["228", "PPJ-QJM-002-100CT"])
    parser.add_argument("--seeds", type=int, nargs="+", default=[223])
    parser.add_argument("--seconds", type=float, default=.25)
    args = parser.parse_args()
    if not .05 <= args.seconds <= 1:
        parser.error("Use a warm slice of 0.05–1 s")
    args.out.mkdir(parents=True, exist_ok=False)
    results = []
    for seed in args.seeds:
        for sample in args.orders:
            modes = [*_CUDA_BATCHES, "adaptive"]
            random.Random(f"{sample}-{seed}").shuffle(modes)
            paired = [trial(args.out, sample, seed, mode, args.seconds) for mode in modes]
            base = next(r for r in paired if r["mode"] == 512)
            target = base["curve"][-1]["length_mm"]
            for r in paired:
                if r["input_sha256"] != base["input_sha256"] or r["curve"][0] != base["curve"][0]:
                    raise RuntimeError("Inconsistent input or initial incumbent")
                r["time_to_512_s"] = None
                if target + 1e-6 < base["curve"][0]["length_mm"]:
                    r["time_to_512_s"] = next((e["s"] for e in r["curve"]
                                               if e["length_mm"] <= target + 1e-6), None)
                print(sample, seed, r["mode"], round(r["curve"][-1]["utilization_pct"], 4),
                      r["launches"], r["layouts_in_time"], round(r["overrun_s"]*1e3, 2),
                      r["time_to_512_s"], flush=True)
            results.extend(paired)
            report = dict(cpu=sorted(os.sched_getaffinity(0)), results=results)
            (args.out / "summary.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
