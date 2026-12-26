"""Six preselected 4E holdouts. Reject incomplete cohorts, never drop a bad pair."""
import argparse
from hashlib import sha256
import json
from math import fsum, isclose
from pathlib import Path
from statistics import fmean, median

from phase4c.cli.compare import combine
from phase4c.study import load, require, score, summarize
from phase4e.campaign import config, identity
from phase4e.gpu.audit import check_windows, verify

SEEDS = (1061, 1303, 1487, 1607, 1879, 2029)
CONTROLS = ("finish", "escape")
BUDGET = 120
OMIT = "V3207-BLUE"
TIMES = (10, 30, 60, 90, 120)
EPS = 1e-8


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def check_design(manifests):
    require(tuple(sorted(m["seed"] for m in manifests)) == SEEDS, "Expected all six holdout seeds")
    first = manifests[0]
    arms = first["arms"]
    names = {p.stem for p in Path("data/orders").glob("*.json")}
    require(len(names) == 11 and OMIT in names and set(CONTROLS) <= set(arms), "Controls / orders")
    settings = {tag: config(tag) for tag in arms}
    for m in manifests:
        require(m["seconds"] == BUDGET and len(m["orders"]) == 11 and set(m["orders"]) == names
                and len(m["arms"]) == len(settings) and set(m["arms"]) == set(settings)
                and m["settings"] == settings and len(set(m["cores"])) == 22
                and all(m[k] == first[k] for k in ("orders", "cores", "topology", "kernel",
                                                    "python", "sha256")), "Holdout matrix changed")
    hashes = first["sha256"]
    must_have = {"original/checker.py", "solver/target/release/strip", "phase4e/campaign.py"}
    must_have.update(f"data/orders/{name}.json" for name in names)
    for cfg in settings.values():
        must_have.update(f"{cfg['lib']}/{f}" for f in ("libcutting.so", "libpopulation.so", "pair.json"))
        if cfg["gpu"]:
            must_have.update(f"pairs4e/cuda/{f}" for f in ("libcutting.so", "libpopulation.so",
                                                           "libpopulation_cuda.so", "build.json"))
    require(must_have <= hashes.keys(), "Missing source or binary fingerprints")
    for path, digest in hashes.items():
        require(fingerprint(Path(path)) == digest, "Changed file: "+path)


def read_cases(root, manifest, report):
    # study independently rebuilds T85/T86/T87, pooled U, 22 CPUs, all
    # triples' hashes, job exits and three verified choices per order.
    rebuilt, hashes = summarize(root, True, hybrid=True)
    require(load(root/"study.json") == dict(sha256=hashes, runs={root.name: rebuilt}), root)
    seed, orders = manifest["seed"], manifest["orders"]
    terminal, gpu = {}, []
    counters = load(root/"counters.json")
    for arm in manifest["arms"]:
        mode = manifest["settings"][arm]["gpu"]
        if mode:
            ids = load(root/arm/"devices.json")
            require(len(ids) == len(set(ids)) == 2, "Two GPU assignments required")
        streams = {}
        for i, name in enumerate(orders):
            path = root/arm/str(seed)/"finish"/name
            tr = load(path/"trace.json")
            require(tr["cpu"] == sorted(manifest["cores"][2*i:2*i+2])
                    and tr["budget_s"] == BUDGET and tr["variant"] == "finish", path)
            if mode:
                d = load(path/"dispatch.json")
                require(d == tr["gpu4e"] and identity(d["uuid"]) == ids[(i+seed) % 2]
                        and d["batch"] == "adaptive" and d["min_items"] == 48
                        and counters[arm][name]["gpu"]["requested_ok"] is True, path)
                gpu.append(verify(tr, mode, d["uuid"]))
            else:
                require(tr["device"] == "cpu" and not tr["stats"].get("gpu_layouts")
                        and "gpu4e" not in tr and "gpu" not in counters[arm][name]
                        and not (path/"dispatch.json").exists(), path)
            stream = [e for e in tr["events"] if e["n"] == 3 and e["s"] <= BUDGET]
            require(all(0 < e["area_mm2"] <= e["fabric_mm2"] and e["length_mm"] > 0
                        and isclose(e["u"], 100*e["area_mm2"]/e["fabric_mm2"], abs_tol=1e-8)
                        for e in stream), path)
            streams[name] = stream
        terminal[arm] = {name: stream[-1] for name, stream in streams.items()}
        record = report[arm]
        require(isclose(fsum(e["length_mm"] for e in terminal[arm].values())/1000,
                        record["length_m"], abs_tol=1e-8), arm)
        for t in TIMES:
            points = [next((e for e in reversed(seq) if e["s"] <= t), None)
                      for seq in streams.values()]
            saved = record["at_s"][str(t)]
            if all(points):
                require(isclose(score(points), saved, abs_tol=1e-8), (arm, t))
            else:
                require(saved is None, (arm, t))
    check_windows(gpu)
    for arm, points in terminal.items():
        require(isclose(score(points.values())-report["finish"]["u"], report[arm]["delta_pp"],
                        rel_tol=0, abs_tol=EPS), arm)
        require(all(isclose(p["area_mm2"], terminal["finish"][n]["area_mm2"])
                    for n, p in points.items()), "Mismatched order area")
    return terminal


def tally(deltas):
    values = list(deltas)
    wins = sum(x > EPS for x in values)
    losses = sum(x < -EPS for x in values)
    return dict(wins=wins, ties=len(values)-wins-losses, losses=losses, n=len(values))


def paired(values):
    return dict(delta_pp=fmean(values.values()), median_pp=median(values.values()),
                by_seed_pp=values, **tally(values.values()))


def restricted(t):
    require(t is None or 0 <= t <= BUDGET, "T87 outside budget")
    return BUDGET if t is None else t


def t87(times):
    missed = sum(t is None for t in times)
    return dict(hits=len(times)-missed, misses=missed, miss_rate=missed/len(times),
                cap_s=BUDGET, restricted_mean_s=fmean(map(restricted, times)))


def diagnostics(runs, cases, arm, base):
    seeds = sorted(runs)
    names = list(cases[seeds[0]][arm])

    def delta(seed, subset):
        arms = cases[seed]
        return score([arms[arm][n] for n in subset]) - score([arms[base][n] for n in subset])

    full = paired({s: delta(s, names) for s in seeds})
    orders, loo = {}, {}
    for name in names:
        orders[name] = paired({s: delta(s, [name]) for s in seeds})
        kept = [n for n in names if n != name]
        loo[name] = paired({s: delta(s, kept) for s in seeds})
    full["by_order"] = orders
    full["order_means"] = tally(v["delta_pp"] for v in orders.values())
    full["order_seed_pairs"] = tally(x for v in orders.values() for x in v["by_seed_pp"].values())
    full["leave_one_order_out"] = loo
    full["without_V3207_BLUE"] = loo[OMIT]
    full["loo_min_pp"] = min(v["delta_pp"] for v in loo.values())
    full["loo_max_pp"] = max(v["delta_pp"] for v in loo.values())
    full["saved_m"] = fmean(runs[s][base]["length_m"]-runs[s][arm]["length_m"] for s in seeds)
    full["t87_restricted_saved_s"] = fmean(
        restricted(runs[s][base]["hit_s"]["87"])-restricted(runs[s][arm]["hit_s"]["87"])
        for s in seeds)
    curve = {}
    for t in map(str, TIMES):
        pairs = [(runs[s][arm]["at_s"][t], runs[s][base]["at_s"][t]) for s in seeds]
        ready = [a-b for a,b in pairs if a is not None and b is not None]
        curve[t] = dict(available=len(ready), total=len(pairs),
                        delta_pp=fmean(ready) if len(ready) == len(pairs) else None)
    full["curve"] = curve
    return full


def compare(roots):
    roots = list(roots)
    manifests = [load(p/"manifest.json") for p in roots]
    check_design(manifests)
    data = combine(roots)
    runs = data["runs"]
    cases = {m["seed"]: read_cases(root, m, runs[m["seed"]])
             for root, m in zip(roots, manifests)}
    data["manifest_sha256"] = {m["seed"]: fingerprint(p/"manifest.json")
                               for p,m in zip(roots, manifests)}
    data["orders"] = manifests[0]["orders"]
    data["settings"] = manifests[0]["settings"]
    data["tie_epsilon_pp"] = EPS
    for arm, summary in data["summary"].items():
        summary["t87"] = t87([runs[s][arm]["hit_s"]["87"] for s in SEEDS])
        for base in CONTROLS:
            summary["vs_"+base] = diagnostics(runs, cases, arm, base)
    return data


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("roots", type=Path, nargs="+")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    data = compare(args.roots)
    payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+"\n"
    with args.output.open("x", encoding="utf-8") as out:
        out.write(payload)
    for arm, row in data["summary"].items():
        print(arm, f"U={row['u']:.6f}", f"T87 misses={row['t87']['misses']}/{len(SEEDS)}",
              *(f"{base}={row['vs_'+base]['delta_pp']:+.6f} pp" for base in CONTROLS))


if __name__ == "__main__":
    main()
