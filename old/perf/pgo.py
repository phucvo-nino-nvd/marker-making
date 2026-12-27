"""Two-stage Rust PGO with separate profiles per cutting gap, never using data/orders."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from .gap import require_gap

ROOT = Path(__file__).resolve().parents[1]
SOLVER = ROOT / "solver"
TRAIN = ROOT / "data/train"
FIT_COUNT = 8
SEED = 941
SECONDS = 2


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def split():
    # Assign by file name, independently of solver output and file ordering.
    files = sorted(TRAIN.glob("set_*.json"))
    if len(files) <= FIT_COUNT:
        raise ValueError("Insufficient data/train cases for separate PGO and evaluation sets")
    fit = sorted(files, key=lambda p: hashlib.sha256(p.name.encode()).digest())[:FIT_COUNT]
    if any(p.is_symlink() or p.resolve().parent != TRAIN for p in fit):
        raise ValueError("PGO input outside data/train")
    return fit, sorted(set(files) - set(fit))


def rustc(*args):
    return subprocess.check_output(["rustc", *args], text=True).strip()


def recipe(cuda, train=False):
    # Include the two vendored crates, build script, CUDA and the profiling recipe.
    files = [p for folder in ("src", "vendor", "cuda") for p in (SOLVER / folder).rglob("*")
             if p.suffix in {".rs", ".toml", ".cu", ".cpp", ".h", ".lock"} and p.is_file()]
    files += [SOLVER / name for name in ("Cargo.toml", "Cargo.lock", "build.rs")]
    files.append(Path(__file__).resolve())
    source = hashlib.sha256()
    for path in sorted(files):
        source.update(str(path.relative_to(ROOT)).encode() + b"\0" + digest(path).encode())
    return dict(source=source.hexdigest(), rustc=rustc("-vV"), cuda=cuda, seed=SEED,
                gap_mm=int(train), seconds=SECONDS,
                train={p.name: digest(p) for p in split()[0]} if train else {},
                synthetic_orders=0 if train else FIT_COUNT)


def profile(folder, cuda, train=False):
    meta = json.loads((folder / "training.json").read_text())
    data = folder / "merged.profdata"
    if meta["recipe"] != recipe(cuda, train) or meta["sha256"] != digest(data):
        raise ValueError("PGO recipe, toolchain, sources or counters changed. Run fit again.")
    return data


def build(folder, env, *, train=False, generate=None, use=None):
    """Use an explicit target for PGO so build scripts and proc macros stay uninstrumented."""
    cmd = ["cargo", "build", "--release", "--locked", "--manifest-path",
           str(SOLVER / "Cargo.toml"), "--target-dir", str(folder), "--bin", "nest"]
    env = env.copy()
    if train:
        cmd += ["--features", "train-gap-1mm"]
    dest = folder
    if generate or use:
        host = next(s[6:] for s in rustc("-vV").splitlines() if s.startswith("host: "))
        cmd += ["--target", host]
        dest /= host
        flag = f"-Cprofile-generate={generate}" if generate else f"-Cprofile-use={use}"
        # Cargo's encoded form preserves paths containing spaces.
        env["CARGO_ENCODED_RUSTFLAGS"] = flag
    subprocess.run(cmd, cwd=ROOT, env=env, check=True)
    return dest / "release/nest"


def _order_fixture(i):
    # Deterministic, asymmetric polygons for the same one-size lane as bench.py.
    # No train or competition input is ever solved at the wrong gap.
    w, h = 170 + 11*i, 240 + 13*i
    return dict(L=1800 + 220*i, W=950 + 40*i, pieces=[
        dict(id="panel", quantity=2, vertices=[[0, 0], [w, 0], [w, h-40],
                                              [w-50, h-40], [w-50, h], [0, h]]),
        dict(id="side", quantity=1+i%3, vertices=[[0, 0], [w, 0], [w-30, h], [20, h]]),
        dict(id="tab", quantity=2, vertices=[[0, 0], [85+i, 0], [85+i, 76], [0, 76]])])


def _check_order(problem, out):
    from checker import Checker

    rows = json.loads(out.read_bytes())["placements"]
    if not rows:
        raise ValueError("Empty PGO order fixture")
    qty = len({r["set_id"] for r in rows})
    order = dict(W=problem["W"], order={"S": qty},
                 pieces=[dict(p, size="S") for p in problem["pieces"]])
    result = dict(markers=[dict(marker_id=1, spreads=[1])],
                  placements=[dict(r, marker_id=1, size="S") for r in rows])
    return Checker(order, cache=False).check(result, limits={"max_length_mm": problem["L"]})


def fit(folder, env, cuda, train=False):
    from solver._sheet import check_file

    tools = Path(rustc("--print", "target-libdir")).parent / "bin"
    merger = Path(os.environ.get("LLVM_PROFDATA", tools / "llvm-profdata"))
    if not merger.is_file():
        raise ValueError("Install matching llvm-tools-preview or set LLVM_PROFDATA")
    meta = recipe(cuda, train)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as work:
        work = Path(work)
        raw = work / "raw"
        raw.mkdir()
        binary = build(folder / "instrumented", env, train=train, generate=raw)
        require_gap(binary, int(train))
        # Keep instrumentation from the metadata probe out of the fit.
        inputs = list(meta["train"])
        for i in range(FIT_COUNT):
            out = work / f"out-{i}.json"
            if train:
                inp = TRAIN / inputs[i]
                problem = json.loads(inp.read_bytes())
            else:
                inp = work / f"synthetic-order-{i}.json"
                problem = _order_fixture(i)
                inp.write_text(json.dumps(problem))
            cmd = [binary, inp, out, "--threads", "1", "--time-limit", str(SECONDS),
                   "--seed", str(SEED)]
            if not train or i % 2:
                cmd += ["--blocks", "1", "--rot-step", "180"]
            run_env = dict(env, CUDA_VISIBLE_DEVICES="", IU_C_RUST="1",
                           LLVM_PROFILE_FILE=str(raw / f"{i}-%p.profraw"))
            subprocess.run(cmd, env=run_env, check=True, timeout=SECONDS + 15)
            score = check_file(problem, out) if train else _check_order(problem, out)
            if not score["valid"]:
                raise ValueError(f"Invalid PGO output for {inp.name}: {score['errors']}")
            if not any(p.stat().st_size for p in raw.glob(f"{i}-*.profraw")):
                raise ValueError(f"Missing LLVM counters for {inp.name}")
        merged = work / "merged.profdata"
        counters = sorted(raw.glob("[0-9]*-*.profraw"))
        subprocess.run([merger, "merge", "-o", merged, *counters], check=True)
        subprocess.run([merger, "show", merged], check=True)
        record = work / "training.json"
        record.write_text(json.dumps(dict(recipe=meta, sha256=digest(merged)), indent=2) + "\n")
        merged.replace(folder / merged.name)
        record.replace(folder / record.name)
    return profile(folder, cuda, train)
