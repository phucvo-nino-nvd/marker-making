import csv
import glob
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

from tqdm import tqdm

from checker import check, set_area

DATA_GLOB = "data/train/set_*.json"
RUNS_DIR = "runs"
DEFAULT_FILES = 20
DEFAULT_CORES_PER_JOB = 4


def run(path, out_dir, slots):
    out = os.path.join(out_dir, os.path.basename(path))
    cores = slots.get()
    try:
        start = time.monotonic()
        with open(out + ".log", "w") as log:
            subprocess.run(["taskset", "-c", cores, sys.executable, "solve.py", path, out], stderr=log, stdout=subprocess.DEVNULL)
        seconds = time.monotonic() - start
    finally:
        slots.put(cores)
    inp = json.load(open(path))
    r = check(inp, json.load(open(out)))
    row = {
        "file": os.path.basename(path),
        "n": r["n"],
        "upper": int(inp["L"] * inp["W"] // set_area(inp)),
        "utilization": round(r["utilization"], 4),
        "valid": r["valid"],
        "seconds": round(seconds, 1),
    }
    tqdm.write(str(row))
    return row, r["WA"]


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_FILES
    per_job = int(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_CORES_PER_JOB
    paths = sorted(glob.glob(DATA_GLOB))
    paths = paths[:: max(1, len(paths) // count)][:count]
    cpus = sorted(os.sched_getaffinity(0))
    jobs = max(1, len(cpus) // per_job)
    slots = Queue()
    for j in range(jobs):
        slots.put(",".join(map(str, cpus[j * per_job:(j + 1) * per_job])))
    out_dir = os.path.join(RUNS_DIR, time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir)
    print(f"{len(paths)} files, {jobs} jobs x {per_job} cores -> {out_dir}", flush=True)

    with ThreadPoolExecutor(jobs) as pool:
        results = list(tqdm(pool.map(lambda p: run(p, out_dir, slots), paths), total=len(paths)))

    rows = [r for r, _ in results]
    with open(os.path.join(out_dir, "results.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    print(f"total WA {sum(wa for _, wa in results):.2f}")
    print(f"mean utilization {sum(r['utilization'] for r in rows) / len(rows):.4f}")
    print(f"invalid {sum(not r['valid'] for r in rows)}, max seconds {max(r['seconds'] for r in rows)}")


if __name__ == "__main__":
    main()
