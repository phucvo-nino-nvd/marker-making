"""Run the native IU v27 solver and validate its output."""

import argparse
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    # Also allow running old/solve.py directly.
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from solver._sheet import check_file
from old.perf.gap import require_gap

TIME_BUDGET = 110
SOLVER_DIR = Path(__file__).resolve().parent / "solver"


def add_solver_arguments(parser):
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--time-limit", type=float, default=TIME_BUDGET)


def v27_command(budget=TIME_BUDGET, seed=1, threads=2):
    """Build once before starting the benchmark clock. Cargo checks the source tree."""
    if not math.isfinite(budget) or budget <= 0:
        raise ValueError("time limit must be positive and finite")
    if not isinstance(threads, int) or threads <= 0:
        raise ValueError("threads must be positive")
    if not isinstance(seed, int) or not 0 <= seed < 1 << 64:
        raise ValueError("seed must be an unsigned 64-bit integer")
    binary = _nest_binary()
    require_gap(binary, 1)
    return [str(binary), "--time-limit", str(budget), "--seed", str(seed), "--threads", str(threads), "-v"]


def _nest_binary():
    # The performance runner builds isolated CPU / CUDA / PGO artifacts.
    # Rebuilding in the default directory here would silently discard the selected one.
    override = os.environ.get("IU_NEST_BIN")
    if override:
        binary = Path(override)
        if not binary.is_absolute() or not binary.is_file() or not os.access(binary, os.X_OK):
            raise ValueError("IU_NEST_BIN must be an absolute path to an executable")
        return binary
    target = SOLVER_DIR / "target" / "train-gap1"
    binary = target / "release" / "nest"
    cargo = shutil.which("cargo") or Path.home() / ".cargo/bin/cargo"
    if Path(cargo).is_file():
        subprocess.run([cargo, "build", "--locked", "--release", "--quiet", "--features",
                        "train-gap-1mm", "--target-dir", target],
                       cwd=SOLVER_DIR, check=True)
    elif not binary.is_file():
        raise FileNotFoundError(f"Install Rust/Cargo to build solver/ or provide {binary}")
    return binary


def solve(inp, path, budget=TIME_BUDGET, *, seed=1, threads=2):
    """Accept a JSON path or an in-memory instance."""
    cmd = v27_command(budget, seed, threads)

    def run(source):
        subprocess.run([*cmd, source, Path(path).absolute()], check=True, timeout=budget + 5, stdout=subprocess.DEVNULL)

    if isinstance(inp, dict):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "input.json"
            source.write_text(json.dumps(inp))
            run(source)
    else:
        source = Path(inp).absolute()
        if source.resolve() == Path(path).resolve():
            raise ValueError("input and output must be different files")
        inp = json.loads(source.read_text())
        run(source)
    result = check_file(inp, path)
    if not result["valid"]:
        raise ValueError(result["errors"][0])
    return result["n"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("input")
    parser.add_argument("output")
    add_solver_arguments(parser)
    parser.add_argument("--threads", type=int, default=2)
    args = parser.parse_args()
    try:
        print(solve(args.input, args.output, args.time_limit, seed=args.seed, threads=args.threads))
    except ValueError as exc:
        parser.error(str(exc))
