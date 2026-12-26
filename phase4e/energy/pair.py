"""Build and check a private Energy + PGO pair with a shared Profile layout."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
from time import monotonic

from phase4c.build import compile_args, sha, validate as validate_cpu
from phase4e import pgo
from phase4e.pgo import CUT, POP, ROOT, SRC
from . import replay

MODE = "epgo"
FLAGS = replay.ARMS["both"]
LIBS = (CUT, POP)
SHARED = ("V", "Shape", "Segment", "Profile", "Band", "Catalogue", "Tables")
DRIVER = "phase4e.energy.pair"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sources(cpu):
    # Reconstruct exactly the production input tree. No WATCH, RNG hook,
    # extended stats or other probes from the private fixed-work replay.
    files = {key: (SRC / key).read_bytes() for key in cpu["source"]}
    require({k: sha256(v).hexdigest() for k, v in files.items()} == cpu["source"], "Source drift")
    names = ("profile.hpp", "relax.hpp")
    changed = replay.transform(*((SRC / n).read_text(encoding="utf-8") for n in names), FLAGS)
    files.update({k: v.encode() for k, v in zip(names, changed)})
    return files


def tree(folder, cpu):
    require(folder.is_dir() and not folder.is_symlink(), "Missing private source tree")
    paths = list(folder.rglob("*"))
    require(not any(p.is_symlink() for p in paths), "Linked private source")
    actual = {str(p.relative_to(folder)): sha(p) for p in paths if p.is_file()}
    expected = {k: sha256(v).hexdigest() for k, v in sources(cpu).items()}
    require(actual == expected, "Private headers or compilation units differ")
    return actual


def drivers():
    return {str(p.relative_to(ROOT)): sha(p) for p in (
        Path(__file__).resolve(), Path(pgo.__file__).resolve(), Path(replay.__file__).resolve(),
        replay.HERE / "floor.hpp", replay.HERE / "visit.hpp")}


def commands(compiler, dest):
    generate, use = pgo.commands(compiler, dest)
    pop = [compiler, *compile_args("cpu", POP), str(dest / POP)]
    for cmd in (generate, use, pop):
        cmd[1:1] = FLAGS
    # Inspect the classes from the two actual release compilations.
    for name, cmd in ((CUT, use), (POP, pop)):
        cmd.insert(1, "-fdump-lang-class=" + str(dest / (name + ".class")))
    return generate, {CUT: use, POP: pop}


def exports(path):
    lines = subprocess.check_output(["nm", "-D", "--defined-only", str(path)], text=True)
    return sorted(line.split()[-1] for line in lines.splitlines()
                  if line.split() and line.split()[-1].startswith(("iu_", "pop_", "repair_")))


def abi(dest):
    info = {}
    for name in LIBS:
        dump = dest / (name + ".class")
        require(dump.is_file() and not dump.is_symlink(), dump)
        text = dump.read_text(errors="replace")
        classes = {}
        for cls in SHARED:
            found = re.findall(r"^Class iu::" + cls + r"\s+size=(\d+) align=(\d+)", text, re.MULTILINE)
            require(len(found) == 1, f"{name}: no unique layout of {cls}")
            classes[cls] = list(map(int, found[0]))
        symbols = exports(dest / name)
        require(symbols and symbols == exports(dest.parent / "cpu" / name), f"ABI symbols: {name}")
        info[name] = dict(layout=classes, symbols=symbols, dump_sha256=sha(dump))
    require(info[CUT]["layout"] == info[POP]["layout"], "Mixed table or profile layouts")
    return info


def validate(directory):
    dest = Path(directory)
    require(dest.name == MODE and dest.is_dir() and not dest.is_symlink(), dest)
    for name in ("pair.json", "training.json", CUT, POP):
        require((dest / name).is_file() and not (dest / name).is_symlink(), dest / name)
    parent = dest.parent / "cpu"
    cpu = validate_cpu(parent)
    meta = json.loads((dest / "pair.json").read_bytes())
    target = Path(meta["commands"][CUT][-1]).parent
    require(target.is_absolute() and target.name == MODE, "Wrong target directory")
    generate, release = commands(cpu["commands"][CUT][0], target)
    expected = dict(mode=MODE, compiler=cpu["compiler"], defines=cpu["defines"] + FLAGS,
                    source=cpu["source"], private_source=tree(dest / "source", cpu),
                    drivers=drivers(), cpu_pair_sha256=sha(parent / "pair.json"),
                    binaries={k: sha(dest / k) for k in LIBS}, commands=release,
                    generate=generate, counters=pgo.counter_hashes(dest),
                    training_sha256=sha(dest / "training.json"), abi=abi(dest))
    for key, value in expected.items():
        require(meta[key] == value, f"EPGO mismatch: {key}")
    require(all(meta["binaries"][k] != cpu["binaries"][k] for k in LIBS)
            and meta["training_binary_sha256"] != meta["binaries"][CUT], "Wrong library pair")
    train = json.loads((dest / "training.json").read_bytes())
    require(train == meta["training"] and train["recipe"] == pgo.RECIPE
            and list(train["orders"]) == list(pgo.TRAIN)
            and train["driver_sha256"] == sha(Path(pgo.__file__)), "Training recipe changed")
    for name, row in train["orders"].items():
        require(row["input_sha256"] == sha(ROOT / "data/orders" / (name + ".json"))
                and row["checker_valid"] and row["n_items"] > 0
                and len(row["checkpoint_sha256"]) == len(row["pose_sha256"]) == 64, name)
    return meta


def build(root, pairs):
    parent, dest = pairs / "cpu", pairs / MODE
    cpu = validate_cpu(parent)
    version = cpu["compiler"]
    compiler = cpu["commands"][CUT][0]
    require("clang" not in version.lower() and
            subprocess.check_output([compiler, "--version"], text=True).splitlines()[0] == version,
            "Use the same GCC installation as the CPU control")
    start = monotonic()
    dest.mkdir()
    (dest / "counters").mkdir()
    folder = dest / "source"
    (folder / "population").mkdir(parents=True)
    for name, data in sources(cpu).items():
        (folder / name).write_bytes(data)
    private = tree(folder, cpu)
    generate, release = commands(compiler, dest)
    subprocess.run(generate, cwd=folder, check=True)
    initial = sha(dest / CUT)
    subprocess.run([sys.executable, "-m", DRIVER, str(root), "--pairs", str(pairs), "--train"],
                   env=dict(os.environ, CUTTING_LIB_DIR=str(dest)), check=True)
    counters = pgo.counter_hashes(dest)
    for name in LIBS:
        subprocess.run(release[name], cwd=folder, check=True)
    require(validate_cpu(parent) == cpu and tree(folder, cpu) == private, "Inputs changed during build")
    meta = dict(mode=MODE, defines=cpu["defines"] + FLAGS, source=cpu["source"], private_source=private,
                compiler=version, drivers=drivers(), binaries={k: sha(dest / k) for k in LIBS},
                cpu_pair_sha256=sha(parent / "pair.json"), commands=release, generate=generate,
                training_binary_sha256=initial, counters=counters, abi=abi(dest),
                training=json.loads((dest / "training.json").read_bytes()),
                training_sha256=sha(dest / "training.json"), build_seconds=monotonic() - start)
    pgo.save(dest / "pair.json", meta)
    print(MODE, validate(dest)["binaries"], flush=True)


def smoke(root, folder):
    """Separate process for each pair. Exercise both sides of the shared pointer."""
    from solver.cutting import native, population
    from solver.cutting.model import by_size
    from solver.cutting.solver import simple_marker

    require(native.LIB == folder / CUT and population.LIB_DIR == folder, "Wrong native pair")
    rows = {}
    for name in pgo.TRAIN:
        _, order, checker, mix, items, initial = pgo.marker(root / name, 45)
        worker = native.Native(order)
        pool = population.Population(worker, rows=192, batch=8, cuda=False)
        try:
            poses = pool.search(items, 941, initial=initial, generations=2)
            require(poses and pool.stats["generations"] == 2 and pool.stats["cpu_layouts"] >= 16
                    and not pool.stats["cuda_layouts"], f"Population failed on {name}")
            # Native reads the profiles constructed by the population DSO.
            trial = worker.search(items, 942, 11, 4, pgo.TIMEOUT, poses)
            require(trial and worker.stats["seconds"] < pgo.TIMEOUT, f"Reconciliation failed: {name}")
            checked = checker.check(simple_marker(mix, order, items, trial), rotation="free", mix=by_size(mix))
            require(checked["valid"], checked["errors"])
            rows[name] = dict(cpu_layouts=pool.stats["cpu_layouts"], length_mm=checked["length_mm"],
                              population_sha256=sha256(json.dumps(poses).encode()).hexdigest(),
                              reconciled_sha256=sha256(json.dumps(trial).encode()).hexdigest())
        finally:
            pool.close()
    print(json.dumps(rows, allow_nan=False))


def smoke_check(root, pairs):
    results = []
    for mode in ("cpu", MODE):
        cmd = [sys.executable, "-m", DRIVER, str(root), "--pairs", str(pairs), "--smoke", mode]
        data = subprocess.check_output(cmd, env=dict(os.environ, CUTTING_LIB_DIR=str(pairs / mode)))
        results.append(json.loads(data))
    require(results[0] == results[1], f"Population parity failed: {results}")
    return results[0]


def summary(rows, paths):
    matched = sum(row["matched"] and row["feasible"] for row in rows)
    result = dict(matched=matched, total=len(rows))
    if rows and matched == len(rows):
        arms = pgo.core.aggregate(rows, paths)["arms"]
        result.update(cpu_s=arms["scalar"]["seconds"], epgo_s=arms[MODE]["seconds"],
                      speedup=arms[MODE]["speedup"], median_speedup=arms[MODE]["median_speedup"],
                      faster=arms[MODE]["faster"])
        if "pgo" in paths:
            ratios = [r["arms"]["pgo"]["median_s"] / r["arms"][MODE]["median_s"] for r in rows]
            result.update(pgo_s=arms["pgo"]["seconds"], vs_pgo=arms["pgo"]["seconds"] / result["epgo_s"],
                          median_vs_pgo=median(ratios), faster_than_pgo=sum(r > 1 for r in ratios))
    return result


def check(root, pairs, output, escape):
    require(not output.exists(), output)
    dest = pairs / MODE
    meta = validate(dest)
    folders = sorted(p.parent for p in root.glob("*/45.json"))
    require(len(folders) == 11 and {p.name for p in folders} ==
            {p.stem for p in (ROOT / "data/orders").glob("*.json")}, "Need 11 original snapshots")
    paths = dict(scalar=pairs / "cpu" / CUT, epgo=dest / CUT)
    controls = dict(cpu=validate_cpu(pairs / "cpu"))
    if (pairs / "pgo").exists():
        controls["pgo"] = pgo.validate(pairs / "pgo")
        paths["pgo"] = pairs / "pgo" / CUT
    for trained in (meta, controls.get("pgo", {})):
        for name, row in trained.get("training", {}).get("orders", {}).items():
            require(row["checkpoint_sha256"] == sha(root / name / "45.json"), name)
    combined = smoke_check(root, pairs)
    cpus = sorted(os.sched_getaffinity(0))[:len(folders)]
    tasks = [(i, cpus[i % len(cpus)], folder, paths) for i, folder in enumerate(folders)]
    with ProcessPoolExecutor(len(cpus)) as pool:
        rows = [row for group in pool.map(pgo.replay, tasks) for row in group]
    require(meta == validate(dest) and ("pgo" not in controls or
            controls["pgo"] == pgo.validate(pairs / "pgo")), "Library pair changed during replay")
    groups = dict(all=summary(rows, paths), trained=summary([r for r in rows if r["trained"]], paths),
                  held_out=summary([r for r in rows if not r["trained"]], paths))
    output.parent.mkdir(parents=True, exist_ok=True)
    pgo.save(output, dict(summary=groups, samples=rows, population=combined, levels=pgo.LEVELS,
                          seeds=pgo.SEEDS, reps=pgo.REPS, style=14, escape=escape, timeout_s=pgo.TIMEOUT,
                          cpu_alias="scalar", pair=meta, controls=controls))
    print(json.dumps(groups), flush=True)
    if groups["all"]["matched"] != 22:
        raise SystemExit("Deployment parity check failed")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--pairs", type=Path, default=Path("pairs4c"))
    cli.add_argument("--output", type=Path, default=Path("runs/epgo-check.json"))
    cli.add_argument("--escape", choices=["on", "off"], default="on")
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true")
    group.add_argument("--train", action="store_true", help=argparse.SUPPRESS)
    group.add_argument("--smoke", choices=["cpu", MODE], help=argparse.SUPPRESS)
    opt = cli.parse_args()
    if not opt.check and opt.escape != "on":
        cli.error("--escape off requires --check")
    for name in ("OMP", "OPENBLAS", "MKL", "NUMEXPR", "RAYON"):
        os.environ[name + "_NUM_THREADS"] = "1"
    os.environ.update(CUDA_VISIBLE_DEVICES="", IU_D_ESCAPE=str(int(opt.escape == "on")))
    os.environ.pop("IU_E_ESCAPE", None)
    os.environ.pop("IU_CUDA_TRACE", None)
    root, pairs = opt.root.resolve(), opt.pairs.resolve()
    if opt.train:
        pgo.train(root, pairs / MODE)
    elif opt.smoke:
        smoke(root, pairs / opt.smoke)
    elif opt.check:
        check(root, pairs, opt.output, opt.escape)
    else:
        build(root, pairs)


if __name__ == "__main__":
    main()
