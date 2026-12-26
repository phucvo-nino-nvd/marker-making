"""Freeze the six-seed design before starting any 120-second trials."""
import argparse
from itertools import permutations
import json
from pathlib import Path
import subprocess
import sys

from phase4e.campaign import checked_pairs, config
from phase4e.compare import BUDGET, CONTROLS, SEEDS


def design(candidates):
    arms = (*CONTROLS, *candidates)
    if len(set(arms)) != len(arms) or len(candidates) not in (1, 2):
        raise ValueError("Choose one or two distinct candidates")
    settings = [config(a) for a in arms]
    if any(a in settings[:i] for i, a in enumerate(settings)):
        raise ValueError("Equivalent arms")
    if len(arms) == 3:
        orders = list(permutations(arms))
    else:
        # Three distinct permutations and their reversals. Each pair runs
        # in both relative orders exactly three times across six seeds.
        first = [(0, 1, 3, 2), (1, 2, 0, 3), (2, 1, 3, 0)]
        orders = [tuple(arms[i] for i in p) for p in first]
        orders.extend([tuple(reversed(a)) for a in orders])
    return [dict(seed=s, arms=list(a), seconds=BUDGET) for s,a in zip(SEEDS, orders, strict=True)]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--candidates", nargs="+", required=True)
    args = cli.parse_args()
    waves = design(args.candidates)
    settings = {a: config(a) for a in waves[0]["arms"]}
    fingerprints = checked_pairs(settings)
    args.root.mkdir(exist_ok=True, parents=True)
    dirs = [args.root/f"e120s{w['seed']}" for w in waves]
    if any(p.exists() for p in dirs):
        raise FileExistsError("Use an empty set of holdout directories")
    plan = dict(waves=waves, settings=settings, binaries=fingerprints)
    with (args.root/"design.json").open("x") as f:
        json.dump(plan, f, indent=2)
        f.write("\n")
    for wave, path in zip(waves, dirs):
        print("Running", path.name, *wave["arms"], flush=True)
        subprocess.run([sys.executable, "-u", "-m", "phase4e.campaign", str(path),
                        "--seconds", str(BUDGET), "--seed", str(wave["seed"]),
                        "--arms", *wave["arms"]], check=True)
        manifest = json.loads((path/"manifest.json").read_bytes())
        if (json.loads((args.root/"design.json").read_bytes()) != plan
                or any(manifest[k] != v for k,v in wave.items())
                or manifest["settings"] != settings
                or any(manifest["sha256"].get(k) != v for k,v in fingerprints.items())):
            raise RuntimeError(f"Deviation from frozen design at {path}")
        report = json.loads((path/"audit.json").read_bytes())
        if any(r["verified"] != 33 or r["on_time"] != 11 or r["duet_failure"]
               for r in report.values()):
            raise RuntimeError(f"Incomplete or late trial at {path}")
        print("Audited", path.name, flush=True)
    subprocess.run([sys.executable, "-m", "phase4e.compare", *map(str, dirs),
                    "--output", str(args.root/"summary.json")], check=True)


if __name__ == "__main__":
    main()
