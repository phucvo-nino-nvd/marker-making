"""Build a clean optional GCC PGO pair, or compare both shipped DSOs."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic

from order_profile.native_replay import ROOT, SRC, TIMEOUT, marker
from phase3a import energy_replay as core
from phase4c.build import compile_args, sha, validate as validate_cpu

CUT, POP = "libcutting.so", "libpopulation.so"
TRAIN = ("228", "IN51", "Z80252")
RECIPE = dict(seed=941, style=14, levels=24, checkpoint=45, escape="on")
SEEDS = (223, 317)
LEVELS, REPS = 48, 3


def save(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, indent=2, allow_nan=False)
        f.write("\n")


def commands(compiler, dest):
    args = compile_args("cpu", CUT)
    counters = str(dest/"counters")
    common = [compiler, *args[:-2]]
    output = [*args[-2:], str(dest/CUT)]
    return ([*common, "-fprofile-generate="+counters, *output],
            [*common, "-fprofile-use="+counters, "-Werror=missing-profile", *output])


def counter_hashes(dest):
    folder = dest/"counters"
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError("Missing GCC counter directory")
    files = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise ValueError("Refusing linked counters")
        if path.is_dir():
            continue
        if (not path.is_file() or path.suffix != ".gcda" or path.stat().st_size <= 12
                or path.read_bytes()[:4] not in (b"adcg", b"gcda")):
            raise ValueError(f"Invalid GCC counter file {path}")
        files[str(path.relative_to(dest))] = sha(path)
    if not files:
        raise ValueError("No profile data")
    return files


def validate(directory):
    dest = Path(directory)
    if dest.name != "pgo" or not dest.is_dir() or dest.is_symlink():
        raise ValueError(f"Invalid PGO directory {dest}")
    for name in ("pair.json", "training.json", CUT, POP):
        if not (dest/name).is_file() or (dest/name).is_symlink():
            raise ValueError(f"Missing regular file {dest/name}")
    parent = dest.parent/"cpu"
    cpu = validate_cpu(parent)
    meta = json.loads((dest/"pair.json").read_bytes())
    if (meta["mode"] != "pgo" or meta["defines"] != cpu["defines"]
            or meta["source"] != cpu["source"] or meta["compiler"] != cpu["compiler"]
            or meta["cpu_pair_sha256"] != sha(parent/"pair.json")):
        raise ValueError("Obsolete source or CPU reference")
    target = Path(meta["commands"][CUT][-1]).parent
    generate, use = commands(cpu["commands"][CUT][0], target)
    if (not target.is_absolute() or target.name != "pgo" or meta["generate"] != generate
            or meta["commands"] != {CUT: use, POP: cpu["commands"][POP]}):
        raise ValueError("Unexpected GCC commands")
    if (meta["binaries"] != {k: sha(dest/k) for k in (CUT, POP)}
            or meta["binaries"][POP] != cpu["binaries"][POP]
            or meta["binaries"][CUT] == cpu["binaries"][CUT]):
        raise ValueError("Invalid PGO library pair")
    if meta["counters"] != counter_hashes(dest) or meta["training_sha256"] != sha(dest/"training.json"):
        raise ValueError("Training profile hash mismatch")
    train = json.loads((dest/"training.json").read_bytes())
    if (train != meta["training"] or train["recipe"] != RECIPE or list(train["orders"]) != list(TRAIN)
            or train["driver_sha256"] != sha(Path(__file__))):
        raise ValueError("Modified GCC training recipe or driver")
    for order, row in train["orders"].items():
        if (row["input_sha256"] != sha(ROOT/"data/orders"/f"{order}.json")
                or len(row["checkpoint_sha256"]) != 64 or len(row["pose_sha256"]) != 64
                or not row["checker_valid"] or row["n_items"] <= 0):
            raise ValueError(f"Invalid training record {order}")
    return meta


def train(root, dest):
    # Run the instrumented binary only in a separate process. GCC flushes
    # its counters at normal process exit before the second compilation.
    from solver.cutting import native
    from solver.cutting.model import by_size
    from solver.cutting.solver import simple_marker

    if native.LIB.resolve() != dest/CUT:
        raise ValueError("Training loaded the wrong library")
    rows = {}
    for name in TRAIN:
        meta, order, checker, mix, items, initial = marker(root/name, RECIPE["checkpoint"])
        worker = native.Native(order)
        poses = worker.search(items, RECIPE["seed"], RECIPE["style"], RECIPE["levels"], TIMEOUT, initial)
        if not poses or worker.stats["seconds"] >= TIMEOUT:
            raise ValueError(f"Training failed on {name}")
        verdict = checker.check(simple_marker(mix, order, items, poses), rotation="free", mix=by_size(mix))
        if not verdict["valid"]:
            raise ValueError(verdict["errors"])
        rows[name] = dict(**meta, checker_valid=True, stats=dict(worker.stats),
                          pose_sha256=hashlib.sha256(json.dumps(poses).encode()).hexdigest())
    save(dest/"training.json", dict(recipe=RECIPE, orders=rows, driver_sha256=sha(Path(__file__))))


def exports(lib):
    symbols = subprocess.check_output(["nm", "-D", "--defined-only", str(lib)], text=True)
    return {s.split()[-1] for s in symbols.splitlines() if s.split() and s.split()[-1].startswith("iu_")}


def build(root, pairs):
    parent, dest = pairs/"cpu", pairs/"pgo"
    cpu = validate_cpu(parent)
    compiler = cpu["commands"][CUT][0]
    version = subprocess.check_output([compiler, "--version"], text=True).splitlines()[0]
    if version != cpu["compiler"] or "clang" in version.lower():
        raise ValueError("Use the same GCC toolchain as the CPU control")
    generate, use = commands(compiler, dest)
    dest.mkdir()
    (dest/"counters").mkdir()
    start = monotonic()
    subprocess.run(generate, cwd=SRC, check=True)
    train_binary = sha(dest/CUT)
    subprocess.run([sys.executable, "-m", "phase4e.pgo", str(root), "--pairs", str(pairs), "--train"],
                   env=dict(os.environ, CUTTING_LIB_DIR=str(dest)), check=True)
    counters = counter_hashes(dest)
    subprocess.run(use, cwd=SRC, check=True)
    symbols = exports(dest/CUT)
    if (symbols != exports(parent/CUT) or "iu_search" not in symbols or "iu_e_rng" in symbols
            or "iu_e_read" in symbols or train_binary == sha(dest/CUT)):
        raise ValueError("Export or training binary mismatch")
    shutil.copyfile(parent/POP, dest/POP)
    meta = dict(mode="pgo", source=cpu["source"], defines=cpu["defines"], compiler=version,
                binaries={k: sha(dest/k) for k in (CUT, POP)}, cpu_pair_sha256=sha(parent/"pair.json"),
                commands={CUT: use, POP: cpu["commands"][POP]}, generate=generate,
                training_binary_sha256=train_binary, counters=counters,
                training=json.loads((dest/"training.json").read_bytes()),
                training_sha256=sha(dest/"training.json"), build_seconds=monotonic()-start)
    save(dest/"pair.json", meta)
    print("pgo", validate(dest)["binaries"], flush=True)


def replay(task):
    index, cpu, folder, paths = task
    os.sched_setaffinity(0, {cpu})
    if os.sched_getaffinity(0) != {cpu}:
        raise RuntimeError("Affinity mismatch")
    core.LEVELS = LEVELS
    case = marker(folder, 45)
    rows = []
    for j, seed in enumerate(SEEDS):
        key = dict(order=folder.name, cpu=cpu, seed=seed, style=14, trained=folder.name in TRAIN)
        row = core.run_sample(paths, case, key, REPS, index+j)
        rows.append(row)
    return rows


def summary(rows):
    matched = sum(row["matched"] and row["feasible"] for row in rows)
    result = dict(matched=matched, total=len(rows))
    if rows and matched == len(rows):
        arms = core.aggregate(rows, ("scalar", "pgo"))["arms"]
        result.update(cpu_s=arms["scalar"]["seconds"], pgo_s=arms["pgo"]["seconds"],
                      speedup=arms["pgo"]["speedup"], median_speedup=arms["pgo"]["median_speedup"],
                      faster=arms["pgo"]["faster"])
    return result


def check(root, pairs, output, escape):
    meta = validate(pairs/"pgo")
    if output.exists():
        raise FileExistsError(output)
    folders = sorted(p.parent for p in root.glob("*/45.json"))
    if len(folders) != 11 or {p.name for p in folders} != {p.stem for p in (ROOT/"data/orders").glob("*.json")}:
        raise ValueError("Need the original 11 snapshots")
    for name, row in meta["training"]["orders"].items():
        if row["checkpoint_sha256"] != sha(root/name/"45.json"):
            raise ValueError(f"Snapshot drift on {name}")
    # Existing replay calls the first arm 'scalar'. It loads the shipped
    # CPU DSO and times only iu_search, with no source probes or RNG taps.
    paths = dict(scalar=pairs/"cpu"/CUT, pgo=pairs/"pgo"/CUT)
    cpus = sorted(os.sched_getaffinity(0))[:len(folders)]
    tasks = [(i, cpus[i % len(cpus)], folder, paths) for i, folder in enumerate(folders)]
    with ProcessPoolExecutor(len(cpus)) as pool:
        rows = [row for group in pool.map(replay, tasks) for row in group]
    if validate(pairs/"pgo") != meta:
        raise ValueError("Library pair changed during replay")
    groups = dict(all=summary(rows), trained=summary([r for r in rows if r["trained"]]),
                  held_out=summary([r for r in rows if not r["trained"]]))
    output.parent.mkdir(parents=True, exist_ok=True)
    save(output, dict(summary=groups, samples=rows, levels=LEVELS, seeds=SEEDS, reps=REPS,
                      style=14, escape=escape, timeout_s=TIMEOUT, cpu_alias="scalar",
                      pair=meta, controls=validate_cpu(pairs/"cpu")))
    print(json.dumps(groups), flush=True)
    if groups["all"]["matched"] != 22:
        raise SystemExit("Deployment parity check failed")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--pairs", type=Path, default=Path("pairs4c"))
    cmd = cli.add_mutually_exclusive_group()
    cmd.add_argument("--check", action="store_true")
    cmd.add_argument("--train", action="store_true", help=argparse.SUPPRESS)
    cli.add_argument("--output", type=Path, default=Path("runs/pgo-check.json"))
    cli.add_argument("--escape", choices=["on", "off"], default="on")
    opt = cli.parse_args()
    if opt.escape != "on" and not opt.check:
        cli.error("--escape is only configurable for --check")
    for name in ("OMP", "OPENBLAS", "MKL", "NUMEXPR", "RAYON"):
        os.environ[name+"_NUM_THREADS"] = "1"
    os.environ.update(CUDA_VISIBLE_DEVICES="", IU_D_ESCAPE=str(int(opt.escape == "on")))
    os.environ.pop("IU_E_ESCAPE", None)
    pairs, root = opt.pairs.resolve(), opt.root.resolve()
    if opt.train:
        train(root, pairs/"pgo")
    elif opt.check:
        check(root, pairs, opt.output, opt.escape)
    else:
        build(root, pairs)


if __name__ == "__main__":
    main()
