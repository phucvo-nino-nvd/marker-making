"""CPU-05 replay on changing 30 s plans, with a cold cache per order.

Example (run from the experiment root, pin one CPU and limit BLAS threads):
python -B -m phase3c.replay ../v2/runs/ab30 --reference ../original/checker.py \
    --baseline ../v2/solver/cutting/checker.py --output replay.json
"""
import argparse
from collections import Counter
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from time import thread_time

import orjson

from solver.cutting import checker


ORIGINAL = "4936098440b0db58e2709e4e35c765210c68bd7df220e9548dd711a485b93a36"
BASELINE = "d808d0b4d4395e04c9a987f207918bca8c4c552caeeff7a2e15c22e0f6e9b833"


def load(path, digest, name):
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Unexpected {name} checker at {path} (use LF files)")
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def replay(args):
    reference = load(args.reference, ORIGINAL, "original_7619e3c")
    baseline = load(args.baseline, BASELINE, "phase3b_v2")
    names = args.orders or sorted(p.stem for p in args.data.glob("*.json"))
    if not names:
        raise ValueError("No orders")
    results = []
    totals = Counter()
    for index, name in enumerate(names):
        raw = (args.data / f"{name}.json").read_bytes()
        inp = orjson.loads(raw)
        ref = reference.Checker(inp, cache=False)
        stats = dict(control=Counter(), cpu05=Counter())
        subjects = dict(control=baseline.Checker(inp, cache_capacity=160, cache_stats=stats["control"]),
                        cpu05=checker.Checker(inp, cache_capacity=160, cache_stats=stats["cpu05"]))
        subjects["cpu05"].enable_overlap_reuse(stats["cpu05"])
        times = Counter()
        samples = []
        for seed in args.seeds:
            for arm in args.arms:
                key = Path(str(seed), arm, name, "30.json")
                snapshot = (args.folder / key).read_bytes()
                items = [c["result"] for c in orjson.loads(snapshot)["candidates"]]
                truth = [ref.check(item) for item in items]
                if len(items) != 3 or not all(row["valid"] for row in truth):
                    raise ValueError(f"Expected three valid candidates at {key}")
                sample = dict(file=key.as_posix(), sha256=sha256(snapshot).hexdigest())
                sequence = list(subjects)
                if (index + len(samples)) % 2:
                    sequence.reverse()
                for label in sequence:
                    subject = subjects[label]
                    t = thread_time()
                    scores = [subject.check(item) for item in items]
                    dt = thread_time() - t
                    if scores != truth:
                        raise ValueError(f"{label} diverged from reference at {key}")
                    sample[label] = dt
                    times[label] += dt
                samples.append(sample)
        for key, value in stats["control"].items():
            if stats["cpu05"][key] != value:
                raise ValueError(f"{name} cache counter diverged: {key}")
        results.append(dict(order=name, input_sha256=sha256(raw).hexdigest(), samples=samples,
                            stats=stats, thread_cpu_s=times))
        totals.update(times)
        totals.update(stats["cpu05"])
        totals["valid_candidates"] += len(samples) * 3
        print(name, {k: round(v, 4) for k, v in times.items()}, flush=True)
    totals["reduction_pct"] = 100 * (1 - totals["cpu05"] / totals["control"])
    print(dict(totals))
    report = dict(reference=ORIGINAL, baseline=BASELINE, results=results, totals=totals,
                  tested=sha256(Path(checker.__file__).read_bytes()).hexdigest())
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--data", type=Path, default=Path("data/orders"))
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--orders", nargs="+")
    parser.add_argument("--seeds", nargs="+", type=int, default=[223, 317, 727])
    parser.add_argument("--arms", nargs="+", default=["both", "pair"])
    options = parser.parse_args()
    if options.output.exists():
        parser.error("Choose a new output path")
    replay(options)
