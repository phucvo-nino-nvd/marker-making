import argparse
import csv
import glob
import json
import math
import os
import shutil
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

from tqdm import tqdm

from checker import check_file, set_area

DATA_GLOB = "data/train/set_*.json"
RUNS_DIR = "runs"
SOLVER_DIR = Path(__file__).resolve().parent / "solver"
DEFAULT_FILES = 20
DEFAULT_CORES_PER_JOB = 4
TIME_BUDGET = 110
TIME_LIMIT = 120


def solver_command(budget=TIME_BUDGET, seed=1, threads=2):
    """Build once before starting the benchmark clock. Cargo checks the source tree."""
    if not math.isfinite(budget) or budget <= 0:
        raise ValueError("time limit must be positive and finite")
    if not isinstance(threads, int) or threads <= 0:
        raise ValueError("threads must be positive")
    if not isinstance(seed, int) or not 0 <= seed < 1 << 64:
        raise ValueError("seed must be an unsigned 64-bit integer")
    target = SOLVER_DIR / "target"
    binary = target / "release" / "nest"
    cargo = shutil.which("cargo") or Path.home() / ".cargo/bin/cargo"
    if Path(cargo).is_file():
        subprocess.run([cargo, "build", "--locked", "--release", "--quiet", "--target-dir", target],
                       cwd=SOLVER_DIR, check=True)
    elif not binary.is_file():
        raise FileNotFoundError("Install Rust/Cargo to build solver/ or provide solver/target/release/nest")
    return [str(binary), "--time-limit", str(budget), "--seed", str(seed), "--threads", str(threads), "-v"]


def evaluate(inp, out, *, a_set=None):
    result = check_file(inp, out, a_set=a_set)
    if not result["valid"]:
        return "INVALID", result["errors"][0], None
    return "SUCCESS", "", result


def run(path, out_dir, slots, *, command=None):
    out = os.path.join(out_dir, os.path.basename(path))
    if Path(path).resolve() == Path(out).resolve():
        raise ValueError("input and output must be different files")
    if command is None:
        command = solver_command()
    inp = json.loads(Path(path).read_text())
    a_set = set_area(inp)
    exit_code = result = None
    cores = slots.get()
    start = time.monotonic()
    try:
        with open(out + ".log", "w") as log:
            proc = subprocess.run(["taskset", "-c", cores, *command, path, out],
                                  check=False, stderr=log, stdout=subprocess.DEVNULL, timeout=TIME_LIMIT)
        exit_code = proc.returncode
    except subprocess.TimeoutExpired:
        status, reason = "TIMEOUT", f"exceeded {TIME_LIMIT}s"
    except OSError as exc:
        status, reason = "CRASH", str(exc)
    finally:
        seconds = time.monotonic() - start
        slots.put(cores)
    if exit_code is not None:
        if seconds > TIME_LIMIT:
            status, reason = "TIMEOUT", f"exceeded {TIME_LIMIT}s"
        elif exit_code:
            status, reason = "CRASH", f"exit code {exit_code}, see solver log"
        else:
            status, reason, result = evaluate(inp, out, a_set=a_set)
    row = {
        "file": os.path.basename(path),
        "n": result["n"] if result else 0,
        "upper": int(inp["L"] * inp["W"] // a_set),
        "utilization": round(result["utilization"], 4) if result else 0.0,
        "valid": status == "SUCCESS",
        "seconds": round(seconds, 3),
        "status": status,
        "exit_code": exit_code,
        "reason": reason,
        "WA": result["WA"] if result else inp["L"] * inp["W"],
    }
    tqdm.write(str(row))
    return row, row["WA"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("count", nargs="?", type=int, default=DEFAULT_FILES)
    parser.add_argument("per_job", nargs="?", type=int, default=DEFAULT_CORES_PER_JOB)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--time-limit", type=float, default=TIME_BUDGET)
    args = parser.parse_args()
    count, per_job = args.count, args.per_job
    if count <= 0 or per_job <= 0:
        parser.error("count and per_job must be positive")
    if args.time_limit > TIME_LIMIT:
        parser.error(f"--time-limit cannot exceed {TIME_LIMIT}s")
    paths = sorted(glob.glob(DATA_GLOB))
    if not paths:
        parser.error(f"no inputs matched {DATA_GLOB}")
    paths = paths[:: max(1, len(paths) // count)][:count]
    cpus = sorted(os.sched_getaffinity(0))
    per_job = min(per_job, len(cpus))
    # Run the actual solver under taskset so a timeout kills the process doing the work.
    try:
        command = solver_command(args.time_limit, args.seed, per_job)
    except ValueError as exc:
        parser.error(str(exc))
    jobs = max(1, len(cpus) // per_job)
    slots = Queue()
    for j in range(jobs):
        slots.put(",".join(map(str, cpus[j * per_job:(j + 1) * per_job])))
    out_dir = os.path.join(RUNS_DIR, time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir)
    print(f"{len(paths)} files, {jobs} jobs x {per_job} cores -> {out_dir}", flush=True)
    Path(out_dir, "command.json").write_text(json.dumps(command))

    with ThreadPoolExecutor(jobs) as pool:
        results = list(tqdm(pool.map(lambda p: run(p, out_dir, slots, command=command), paths), total=len(paths)))

    rows = [r for r, _ in results]
    with open(os.path.join(out_dir, "results.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    print(f"total WA {sum(wa for _, wa in results):.2f}")
    print(f"mean utilization {sum(r['utilization'] for r in rows) / len(rows):.4f}")
    print(f"invalid {sum(not r['valid'] for r in rows)}, max seconds {max(r['seconds'] for r in rows)}")
    print(dict(Counter(r["status"] for r in rows)))
    if any(r["status"] != "SUCCESS" for r in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
