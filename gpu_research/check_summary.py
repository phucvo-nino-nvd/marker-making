"""Offline checks of the two published aggregates. No CUDA or raw inputs required."""
import json
import math
from pathlib import Path
from statistics import median

DATA = Path(__file__).resolve().parent / "benchmarks"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_gpu(gpu):
    replay = gpu["replay"]
    comparisons = sum(test["n"] for v in replay.values() for test in v["checks"].values())
    require(comparisons == 840, "GPU replay comparison count changed")
    for phase, count in (("screen2", 50), ("holdout2", 40)):
        test = replay[phase]["checks"]["slots/full/cache"]
        require(test["n"] == test["ok"] == test["exact"] == count, "slots byte mismatch")
    ratios = gpu["cache_holdout_ratio_by_training_case"]
    speedup = median(ratios.values())
    require(len(ratios) == 4 and math.isclose(speedup, replay["holdout2"]["speedup"]["cache"]),
            "cache replay median differs")
    for key, expected in (("ab_multi", (24, 477, 479)), ("ab_solo", (3, 67, 65))):
        s = gpu["solver"][key]
        a, b, pairs = s["A"], s["B"], s["pairs"]
        require((pairs["pairs"], a["n"], b["n"]) == expected, f"unexpected {key} totals")
        require(a["solves"] == b["solves"] == sum(pairs[k] for k in ("win", "loss", "tie"))
                == pairs["pairs"], f"bad {key} counts")
        require(sum(y-x for _, x, y in pairs["changes"]) == b["n"]-a["n"], f"bad {key} deltas")
        for side in (a, b):
            require(side["slot_fail"] == side["watchdog"] == side["fallback"] == 0, key)
            post = side["slots"]["sum_ms"] - side["slots"]["sum_setup_ms"]
            require(math.isclose(post / (10 * side["duration_s"]), side["slot_post_setup_pct"]),
                    f"bad {key} slots time share")
    share = gpu["solver"]["ab_multi"]["A"]["slot_post_setup_pct"]
    print(f"A100 slots {speedup:.4f}x; fixed-work total-time estimate {share*(1-1/speedup):.4f}%")


def check_orders(cpu):
    rows, samples = cpu["cases_600s"], cpu["samples"]
    require(len(rows) == len({r["case"] for r in rows}) == 11, "need 11 distinct orders")
    require([s["checkpoint_s"] for s in samples] == [10, 30, 60, 120, 300, 600], "checkpoints")
    for s in samples:
        require(s["valid_orders"] == 11 and s["valid_plans"] == 33, "reference checker count")
        require(0 < s["latest_write_s"] < s["checkpoint_s"], "late plan")
    last = samples[-1]
    require(last["strict_plans"] == 33 and all(0 < r["elapsed_s"] < 600 for r in rows),
            "final validity or deadline")
    require(last["markers"] == sum(r["markers"] for r in rows) == 55, "marker count")
    for r in rows:
        require(math.isclose(100*r["pattern_m2"]/r["fabric_m2"], r["utilization_pct"]), r["case"])
    length = math.fsum(r["length_m"] for r in rows)
    u = 100*math.fsum(r["pattern_m2"] for r in rows)/math.fsum(r["fabric_m2"] for r in rows)
    require(math.isclose(length, last["length_m"]) and math.isclose(u, last["utilization_pct"]),
            "pooled area or length differs")
    print(f"Cutting Plan CPU: {u:.6f}%, {length:.3f} m, {last['markers']} selected markers")


if __name__ == "__main__":
    check_gpu(json.loads((DATA/"a100.json").read_bytes()))
    check_orders(json.loads((DATA/"cutting-plan.json").read_bytes()))
