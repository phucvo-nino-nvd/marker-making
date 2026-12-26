#!/usr/bin/env python3
"""Paired Linux solver waves. Use a fresh output directory for each invocation."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
TAGS = {"[SLOT] code=": "slot", "[CUDA] n=": "cuda", "[CUDA] verified n=": "verified",
        "[CUDA] CPU fallback rc=": "fallback", "[MAIN] wrote n=": "wrote"}


def scalar(value):
    if value in ("true", "false"):
        return value == "true"
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    if re.fullmatch(r"-?\d+\.\d+", value):
        return float(value)
    return value


def parse_log(path):
    events = {kind: [] for kind in TAGS.values()}
    with path.open(errors="replace") as log:
        for line in log:
            for tag, kind in TAGS.items():
                offset = line.find(tag)
                if offset < 0:
                    continue
                fields = {k: scalar(v) for k, v in re.findall(r"(\w+)=(\S+)", line[offset:])}
                if not fields:
                    break  # A killed solver can leave its final log line incomplete.
                events[kind].append(fields["n"] if kind == "wrote" else fields)
                break
    counts = {k: len(v) for k, v in events.items()}
    counts["slot_ok"] = sum(e.get("code") == 0 for e in events["slot"])
    counts["gpu_completed"] = counts["slot_ok"] + counts["cuda"]
    counts["gpu_attempts"] = counts["slot"] + counts["cuda"] + counts["fallback"]
    return {**events, "counts": counts}


def input_path(case):
    return ROOT / "data" / "train" / f"set_{case}.json"


def run(args, variant, binary, repetition, case, cpus):
    folder = Path(f"r{repetition:03d}") / variant / case
    work = args.out / folder
    work.mkdir(parents=True)
    log, solution = work / "solver.log", work / "solution.json"
    env = os.environ.copy()
    env.pop("IU_CAPTURE_DIR", None)
    env.pop("IU_CAPTURE_LIMIT", None)
    capture = None
    if args.capture and variant == "A":
        capture = work / "capture"
        capture.mkdir()
        env.update(IU_CAPTURE_DIR=str(capture), IU_CAPTURE_LIMIT="2")
    command = ["taskset", "-c", cpus, str(binary), "--time-limit", str(args.budget),
               "--seed", str(args.seed), "--threads", "2", "-v", str(input_path(case)), str(solution)]
    status, reason, code = "SUCCESS", "", None
    stdout_log = work / "stdout.log"
    with log.open("xb") as stderr, stdout_log.open("xb") as stdout:
        start = time.monotonic()
        try:
            code = subprocess.run(command, stdout=stdout, stderr=stderr,
                                  env=env, timeout=args.timeout, check=False).returncode
        except subprocess.TimeoutExpired:
            status, reason = "TIMEOUT", f"exceeded {args.timeout}s"
        except OSError as exc:
            status, reason = "CRASH", str(exc)
        elapsed = time.monotonic() - start
    if code is not None and elapsed > args.timeout:
        status, reason = "TIMEOUT", f"exceeded {args.timeout}s"
    elif code:
        status, reason = "CRASH", f"exit code {code}"
    return dict(variant=variant, round=repetition, seed=args.seed, case=case, binary=str(binary),
                cpus=cpus, budget=args.budget, timeout=args.timeout, elapsed=round(elapsed, 6),
                exit_code=code, status=status, reason=reason, solution=str(folder / solution.name),
                watchdog=b"watchdog=1" in stdout_log.read_bytes(),
                log=str(folder / log.name), capture_dir=str(folder / capture.name) if capture else None)


def evaluate(out, row, check_file):
    inp = json.loads(input_path(row["case"]).read_text())
    result = check_file(inp, out / row["solution"])
    if row["status"] == "SUCCESS" and not result["valid"]:
        row.update(status="INVALID", reason=result["errors"][0])
    # A valid intermediate file after a timeout is still a failed timed run.
    valid = row["status"] == "SUCCESS"
    row.update(valid=valid, checker_valid=result["valid"], n=result["n"] if valid else 0,
               WA=result["WA"] if valid else inp["L"] * inp["W"],
               utilization=result["utilization"] if valid else 0.0)
    row.update(parse_log(out / row["log"]))
    return row


def waves(args):
    variants = [("A", args.a)] + ([("B", args.b)] if args.b else [])
    for repetition in range(1, args.rounds + 1):
        for group, first in enumerate(range(0, len(args.cases), args.jobs)):
            cases = args.cases[first:first + args.jobs]
            # Balance order effects without changing which CPU pair handles a case.
            for variant, binary in (variants if (group + repetition) % 2 else variants[::-1]):
                yield variant, binary, repetition, cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--a", required=True, type=Path)
    parser.add_argument("--b", type=Path)
    parser.add_argument("--cases", default="000002,000003,000290,000000")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--budget", type=float, default=290)
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--seed", type=int, default=223)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--capture", action="store_true", help="record up to two fixtures per kind on A only")
    args = parser.parse_args()
    if args.capture and args.b:
        parser.error("capture must be run separately from A/B")
    uid = os.environ.get("IU_CUDA_UUID")
    if (not uid or uid != os.environ.get("CUDA_VISIBLE_DEVICES")
            or os.environ.get("IU_CUDA") != "1" or not os.environ.get("IU_CUDA_GATES")
            or not (Path(os.environ["IU_CUDA_GATES"]) / "0").is_file()):
        parser.error("source .gpu/env.sh first (single GPU, visible UUID and gate required)")
    if not 0 < args.budget <= args.timeout < math.inf or not 0 <= args.seed < 1 << 64:
        parser.error("require 0 < budget <= timeout < infinity and a u64 seed")
    if args.rounds < 1 or args.jobs < 1:
        parser.error("rounds and jobs must be positive")
    args.cases = [case.strip() for case in args.cases.split(",")]
    if len(set(args.cases)) != len(args.cases):
        parser.error("duplicate cases, use --rounds to repeat")
    for case in args.cases:
        if not re.fullmatch(r"[0-9]{6}", case) or not input_path(case).is_file():
            parser.error(f"expected six-digit training case, got {case!r}")
    for key in ("a", "b"):
        binary = getattr(args, key)
        if binary:
            if not binary.is_file() or not os.access(binary, os.X_OK):
                parser.error(f"not executable: {binary}")
            setattr(args, key, binary.resolve())
    if not hasattr(os, "sched_getaffinity") or not shutil.which("taskset"):
        parser.error("Linux CPU affinity and taskset required")
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) < 2 * args.jobs:
        parser.error(f"need two CPUs per job, have {len(cpus)} available")
    pairs = [f"{cpus[2*i]},{cpus[2*i+1]}" for i in range(args.jobs)]
    from checker import check_file  # Verify dependencies before launching the first solver.
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        parser.error("output directory must be fresh or empty")
    success = True
    with (args.out / "results.jsonl").open("x") as results, ThreadPoolExecutor(args.jobs) as pool:
        for variant, binary, repetition, cases in waves(args):
            futures = [pool.submit(run, args, variant, binary, repetition, case, pair)
                       for case, pair in zip(cases, pairs)]
            # Run the independent checker only after every timed solver in the wave exits.
            rows = [future.result() for future in futures]
            for row in rows:
                evaluate(args.out, row, check_file)
                success &= row["valid"]
                print(json.dumps(row, allow_nan=False), file=results, flush=True)
                print(repetition, variant, row["case"], row["status"], row["elapsed"],
                      row["n"], row["WA"], row["counts"], flush=True)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
