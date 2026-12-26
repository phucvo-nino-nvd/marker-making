"""Check the opt-out path against the PR and measure pivots on real fixed markers."""
import argparse
import ctypes as ct
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from order_profile.native_replay import FLAGS, SRC, marker

LEVELS = 48
TIMEOUT = 15.
REF = "07c7b8c5c6ddc15fd4e880af8810598890989222"


def build(src, dest, counted):
    dest.mkdir()
    probe = '#include "kernel.cpp"\n'
    if counted:
        probe += 'extern "C" unsigned iu_probe(){return iu::escape4d::pivots;}\n'
    defs = ["-DIU_C_CPU"] + (["-DIU_D_ESCAPE_TRACE"] if counted else [])
    subprocess.run([os.environ.get("CXX", "c++"), *FLAGS, *defs, "-I", str(src),
                    "-x", "c++", "-", "-o", str(dest/"libcutting.so")],
                   check=True, input=probe, text=True)


def worker(root, arm):
    from solver.cutting.native import Native
    from solver.cutting.solver import simple_marker
    from solver.cutting.model import by_size

    results = {}
    for folder in sorted(f for f in root.iterdir() if f.is_dir()):
        info, order, checker, mix, items, initial = marker(folder, 45)
        w = Native(order)
        if arm != "ref":
            w.lib.iu_probe.restype = ct.c_uint
        for seed in (223, 317):
            before = 0 if arm == "ref" else w.lib.iu_probe()
            start = monotonic()
            poses = w.search(items, seed, 14, LEVELS, TIMEOUT, initial)
            after = 0 if arm == "ref" else w.lib.iu_probe()
            if monotonic()-start >= TIMEOUT or not poses:
                raise ValueError((folder, seed, "no complete search"))
            result = checker.check(simple_marker(mix,order,items,poses),
                                   rotation="free", mix=by_size(mix))
            if not result["valid"]:
                raise ValueError(result["errors"])
            key = f"{folder.name}/{seed}"
            results[key] = dict(n=len(items), start_mm=info["start_mm"],
                                checkpoint=info["checkpoint_sha256"], pivots=after-before,
                                length_mm=result["length_mm"],
                                pose_hash=sha256(json.dumps(poses).encode()).hexdigest())
    return results


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--reference", type=Path)
    cli.add_argument("--output", type=Path)
    cli.add_argument("--worker", choices=["ref","off","on"])
    args = cli.parse_args()
    if args.worker:
        print(json.dumps(worker(args.root, args.worker)))
        return
    if not args.reference or not args.output:
        cli.error("Provide the extracted 4C native source directory and an output file")
    with TemporaryDirectory() as tmp:
        orig, trial = Path(tmp)/"orig", Path(tmp)/"trial"
        build(args.reference.resolve(), orig, False)
        build(SRC, trial, True)
        runs = {}
        for arm in ("ref", "off", "on"):
            env = dict(os.environ, CUTTING_LIB_DIR=str(orig if arm=="ref" else trial),
                       IU_D_ESCAPE=str(int(arm=="on")))
            runs[arm] = json.loads(subprocess.check_output(
                [sys.executable, "-m", "phase4d.checks.replay", str(args.root), "--worker", arm],
                env=env))
    if runs["ref"] != runs["off"] or len(runs["ref"]) != 22:
        raise ValueError("4C versus 4D-off parity check failed")
    if runs["on"].keys() != runs["ref"].keys():
        raise ValueError("Unpaired results")
    deltas = [runs["ref"][k]["length_mm"]-r["length_mm"] for k,r in runs["on"].items()]
    counts = [v["pivots"] for v in runs["on"].values()]
    summary = dict(reference=REF, levels=LEVELS, samples=len(deltas), parity=True,
                   pivot_samples=sum(x>0 for x in counts), pivots=sum(counts),
                   shorter=sum(v>1e-6 for v in deltas), longer=sum(v < -1e-6 for v in deltas))
    if not sum(counts):
        raise ValueError("No actual pivot on these markers")
    with args.output.open("x") as f:
        json.dump(dict(summary=summary, runs=runs), f, indent=2, allow_nan=False)
        f.write("\n")
    print(summary)


if __name__ == "__main__":
    main()
