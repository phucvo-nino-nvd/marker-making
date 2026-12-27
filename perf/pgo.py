"""Two-stage Rust PGO. Fit on a fixed subset of train, never on data/orders."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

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


def recipe(cuda):
    # Include the two vendored crates, build script, CUDA and the profiling recipe.
    files = [p for folder in ("src", "vendor", "cuda") for p in (SOLVER / folder).rglob("*")
             if p.suffix in {".rs", ".toml", ".cu", ".cpp", ".h", ".lock"} and p.is_file()]
    files += [SOLVER / name for name in ("Cargo.toml", "Cargo.lock", "build.rs")]
    files.append(Path(__file__).resolve())
    source = hashlib.sha256()
    for path in sorted(files):
        source.update(str(path.relative_to(ROOT)).encode() + b"\0" + digest(path).encode())
    return dict(source=source.hexdigest(), rustc=rustc("-vV"), cuda=cuda, seed=SEED,
                seconds=SECONDS, train={p.name: digest(p) for p in split()[0]})


def profile(folder, cuda):
    meta = json.loads((folder / "training.json").read_text())
    data = folder / "merged.profdata"
    if meta["recipe"] != recipe(cuda) or meta["sha256"] != digest(data):
        raise ValueError("PGO recipe, toolchain, sources or counters changed. Run fit again.")
    return data


def build(folder, env, *, generate=None, use=None):
    """Use an explicit target for PGO so build scripts and proc macros stay uninstrumented."""
    cmd = ["cargo", "build", "--release", "--locked", "--manifest-path",
           str(SOLVER / "Cargo.toml"), "--target-dir", str(folder), "--bin", "nest"]
    env = env.copy()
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


def fit(folder, env, cuda):
    from checker import check_file

    tools = Path(rustc("--print", "target-libdir")).parent / "bin"
    merger = Path(os.environ.get("LLVM_PROFDATA", tools / "llvm-profdata"))
    if not merger.is_file():
        raise ValueError("Install matching llvm-tools-preview or set LLVM_PROFDATA")
    meta = recipe(cuda)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as work:
        work = Path(work)
        raw = work / "raw"
        raw.mkdir()
        binary = build(folder / "instrumented", env, generate=raw)
        # Exercise both entry patterns without feeding any competition orders to rustc.
        # Even in the CUDA build these short profile collection runs are CPU-only.
        for i, name in enumerate(meta["train"]):
            inp, out = TRAIN / name, work / f"{i}.json"
            cmd = [binary, inp, out, "--threads", "1", "--time-limit", str(SECONDS),
                   "--seed", str(SEED)]
            if i % 2:
                cmd += ["--blocks", "1", "--rot-step", "180"]
            run_env = dict(env, CUDA_VISIBLE_DEVICES="", IU_C_RUST="1",
                           LLVM_PROFILE_FILE=str(raw / f"{i}-%p.profraw"))
            subprocess.run(cmd, env=run_env, check=True, timeout=SECONDS + 15)
            if not check_file(json.loads(inp.read_bytes()), out)["valid"]:
                raise ValueError(f"Invalid PGO output for {name}")
            if not any(p.stat().st_size for p in raw.glob(f"{i}-*.profraw")):
                raise ValueError(f"Missing LLVM counters for {name}")
        merged = work / "merged.profdata"
        subprocess.run([merger, "merge", "-o", merged, raw], check=True)
        subprocess.run([merger, "show", merged], check=True)
        record = work / "training.json"
        record.write_text(json.dumps(dict(recipe=meta, sha256=digest(merged)), indent=2) + "\n")
        merged.replace(folder / merged.name)
        record.replace(folder / record.name)
    return profile(folder, cuda)
