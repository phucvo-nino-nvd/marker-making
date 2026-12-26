"""Check raw CPU cohorts against their paired phase3a.summarize reports.

Run from the checkout root with RAW followed by one comparison directory per
challenger. Reuse the cache-free final geometry checks by exact snapshot hash.
Intermediate times describe trace publications, not additional geometry audits.
"""
import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import product
import json
import math
from pathlib import Path
from statistics import fmean


def require(ok, where):
    if not ok:
        raise ValueError(f"Inconsistent CPU experiment: {where}")


def close(a, b):
    return math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-9)


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def inspect(folder, job, limit, checked, source, width):
    seed, order, tag = job["seed"], job["order"], job["variant"]
    path = folder / str(seed) / tag / order
    tr = load(path / "trace.json")
    modern = tag in ("base3b", "overlap", "schedule", "both3c")
    duet = modern or tag in ("duet", "both")
    if modern:
        require(tr["profile_overlap"] is (tag in ("overlap", "both3c"))
                and tr["profile_schedule"] is (tag in ("schedule", "both3c")),
                f"{path} CPU-05/06 flags")
    require((tr["seed"], tr["order"], tr["variant"], tr["budget_s"]) == (seed, order, tag, limit)
            and tr["profile_pair"] is True and tr["profile_duet"] is duet
            and tr["profile_check"] is (modern or tag in ("check", "both"))
            and tr["rotation"] == "free" and tr["device"] == "cpu"
            and tr["stats"]["native_calls"] > 0 and not tr["stats"].get("gpu_layouts")
            and not job["gpu"] and tr["cpu"] == sorted(map(int, job["cores"].split(","))),
            f"{path} arm or backend")
    require(checked["valid"] is True and checked["verified"] == checked["choices"] == 3
            and checked["input_sha256"] == tr["input_sha256"] == source
            and checked["sha256"] == digest(path / f"{limit}.json"), f"{path} verified snapshot")
    start = tr["solver_start_s"]
    reserve = min(.55, .05 * limit) if duet else 0
    require((start == 0 if duet else start >= tr["startup_s"])
            and close(tr["stats"].get("wall_reserve_s", 0), reserve)
            and close(tr["solver_deadline_s"], start + limit - reserve)
            and 0 <= tr["startup_s"] <= job["first3"] <= limit
            and job["first3"] == tr["first3_wall_s"]
            and tr["last_write_s"] == job["last"] <= job["exit_s"] < math.inf,
            f"{path} clocks")
    points = []
    before, count, previous = tr["startup_s"], 0, 0
    for e in tr["events"]:
        require(before <= e["s"] <= job["last"] and count <= e["n"] <= 3 and e["n"] >= 1
                and e["u"] >= previous - 1e-8 and e["length_mm"] > 0
                and close(e["area_mm2"], checked["area_mm2"])
                and close(e["fabric_mm2"], width * e["length_mm"])
                and close(e["u"], 100 * e["area_mm2"] / e["fabric_mm2"]),
                f"{path} publication at {e['s']}")
        before, count, previous = e["s"], e["n"], e["u"]
        if count == 3 and before <= limit:
            points.append(e)
    require(points and points[0]["s"] == job["first3"]
            and points[-1] == tr["checkpoints"][str(limit)]
            and points[-1]["s"] == checked["ready_s"] >= start + checked["elapsed_s"] - 1e-9
            and close(points[-1]["u"], checked["utilization_pct"])
            and close(points[-1]["length_mm"], checked["length_mm"])
            and close(points[-1]["fabric_mm2"], checked["fabric_mm2"])
            and job["u"] == points[-1]["u"], f"{path} cutoff")
    return points


def pool(rows):
    area = math.fsum(e["area_mm2"] for e in rows)
    fabric = math.fsum(e["fabric_mm2"] for e in rows)
    return 100 * (area / fabric), math.fsum(e["length_mm"] for e in rows) / 1000


def pooled_hit(streams, goal):
    # Group simultaneous publications to avoid comparing dicts at equal times.
    by_time = defaultdict(dict)
    for name, events in streams.items():
        for event in events:
            by_time[event["s"]][name] = event
    current = {}
    for t, updates in sorted(by_time.items()):
        current.update(updates)
        if len(current) == len(streams) and pool(current.values())[0] >= goal - 1e-8:
            return t
    return None


def check_group(events, seed, arm, names, group, budget, reference="pair"):
    streams = {tag: {n: events[seed, n, tag] for n in names} for tag in (reference, arm)}
    require(set(group["orders"]) == set(names), f"{seed} {arm} order list")
    for n, pair in group["orders"].items():
        target = streams[reference][n][-1]["u"]
        require(close(target, pair["baseline_target"])
                and close(streams[arm][n][-1]["u"] - target, pair["delta_pp"]), n)
        for tag, field in ((reference, "baseline_hit"), (arm, "trial_hit")):
            hit = next((e["s"] for e in streams[tag][n] if e["u"] >= target - 1e-8), None)
            require(hit == pair[field], f"{n} {field}")
    for t in sorted({5, 10, 15, 30, 60, 120, budget}):
        if t > budget:
            break
        mark = group["marks"].get(str(t))
        samples = {tag: [next((e for e in reversed(rows) if e["s"] <= t), None)
                         for rows in by_order.values()] for tag, by_order in streams.items()}
        if any(None in rows for rows in samples.values()):
            require(mark is None, f"partial mark {t}")
            continue
        where = f"seed {seed}, {arm}, {len(names)} orders at {t}s"
        base, trial = pool(samples[reference]), pool(samples[arm])
        deltas = [b["u"] - a["u"] for a, b in zip(samples[reference], samples[arm])]
        require(mark and close(base[0], mark[reference]["u"]) and close(trial[0], mark[arm]["u"])
                and close(base[1], mark[reference]["length_m"]) and close(trial[1], mark[arm]["length_m"])
                and close(trial[0] - base[0], mark["delta_pp"])
                and close(base[1] - trial[1], mark["saved_m"])
                and sum(d > 1e-7 for d in deltas) == mark["wins"]
                and sum(d < -1e-7 for d in deltas) == mark["losses"], where)
        if t == budget:
            return dict(seed=seed, delta_pp=trial[0] - base[0], saved_m=base[1] - trial[1],
                        pool_hit_s={tag: pooled_hit(rows, base[0]) for tag, rows in streams.items()})


def audit(raw, comparisons):
    meta = load(raw / "manifest.json")
    budget, names, seeds, tags = (meta[k] for k in ("seconds", "orders", "seeds", "variants"))
    allowed = {"pair":{"pair", "duet", "check", "both"},
               "base3b":{"base3b", "overlap", "schedule", "both3c"}}
    require(len(tags) > 1 and set(tags) <= allowed.get(tags[0], set())
            and all(xs and len(xs) == len(set(xs)) for xs in (seeds, names, tags)), "manifest")
    expected = set(product(seeds, names, tags))
    jobs = [json.loads(line) for line in (raw / "times.jsonl").read_text().splitlines()]
    index = {(j["seed"], j["order"], j["variant"]): j for j in jobs}
    require(len(index) == len(jobs) and index.keys() == expected, "trial matrix")
    physical = meta["topology"]
    require(len(set(physical.values())) == len(physical) == len(meta["cores"]), "topology")
    waves, used = {}, defaultdict(set)
    for (s, n, tag), j in index.items():
        cores = set(map(int, j["cores"].split(",")))
        wave = j["wave"]
        require(waves.setdefault((s, n), wave) == wave and len(cores) == 2
                and cores <= set(meta["cores"]) and not used[wave].intersection(cores),
                f"CPU assignment {s} {n} {tag}")
        used[wave].update(cores)

    checked, reports = {}, {}
    for directory in comparisons:
        report = load(directory / "summary.json")
        reference, arm = report["variants"]
        require(reference == tags[0] and arm in tags[1:] and arm not in reports
                and report["budget"] == budget and set(report["orders"]) == set(names)
                and set(report["results"]) == set(map(str, seeds)), directory)
        reports[arm] = report
        cases = report["cases"]
        subset = {(r["seed"], r["name"], r["tag"]) for r in cases}
        require(len(subset) == len(cases) and report["verified"] == 3 * len(cases)
                and subset == set(product(seeds, names, report["variants"])), directory)
        for r in cases:
            key = r["seed"], r["name"], r["tag"]
            job = index[key]
            require(checked.setdefault(key, r["check"]) == r["check"]
                    and r["exit"] == job["exit_s"] and r["first3"] == job["first3"]
                    and r["last_write"] == job["last"], key)
    require(reports.keys() == set(tags[1:]), "missing arm")
    inputs = {n: Path("data/orders", n + ".json") for n in names}
    source = {n: (digest(p), load(p)["W"]) for n, p in inputs.items()}
    events = {k: inspect(raw, j, budget, checked[k], *source[k[1]]) for k, j in index.items()}
    results = {}
    for arm, report in reports.items():
        rows = []
        for s in seeds:
            groups = report["results"][str(s)]
            rows.append(check_group(events, s, arm, names, groups["all"], budget, tags[0]))
            main = [n for n in names if n != "dev3-105-pcs"]
            if main:
                check_group(events, s, arm, main, groups["main"], budget, tags[0])
        for field in ("delta_pp", "saved_m"):
            require(close(fmean(row[field] for row in rows), report["mean_" + field]), arm)
        results[arm] = rows
    return dict(budget_s=budget, unique_cases=len(jobs), verified_candidates=3 * len(jobs),
                comparisons=results, time_source="trace only, final triples checked by phase3a.summarize")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("raw", type=Path)
    cli.add_argument("comparisons", type=Path, nargs="+")
    args = cli.parse_args()
    print(json.dumps(audit(args.raw, args.comparisons), indent=2, allow_nan=False))
