"""Build, validate settings and invoke the existing bench drivers from the repo root."""
import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys

from . import pgo
from .gap import require_gap


@dataclass(frozen=True)
class Mode:
    avx: bool = False
    checker: bool = False
    cuda: bool = False
    cache: bool = False
    pgo: bool = False
    rotation_cache: bool = False
    rust_launcher: bool = False


MODES = {
    "baseline": Mode(),
    "avx": Mode(avx=True),
    "cpu": Mode(avx=True, checker=True),
    "cpu-rot": Mode(avx=True, checker=True, rotation_cache=True),
    "gpu-base": Mode(cuda=True),
    "gpu-avx": Mode(avx=True, cuda=True),
    "hybrid": Mode(avx=True, cuda=True, cache=True),
    "hybrid-rust": Mode(avx=True, cuda=True, cache=True, rust_launcher=True),
    "pgo": Mode(avx=True, checker=True, pgo=True),
    "all": Mode(avx=True, cuda=True, cache=True, pgo=True),
}


def settings(mode):
    env = os.environ.copy()
    # Do not inherit instrumentation, CPU codegen flags or a binary from another run.
    for name in ("RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "LLVM_PROFILE_FILE", "IU_NEST_BIN", "IU_TRAIN_BIN",
                 "CARGO_BUILD_TARGET", "RUSTC", "CARGO_BUILD_RUSTC", "CARGO_BUILD_RUSTFLAGS"):
        env.pop(name, None)
    for name in list(env):
        if name.startswith("CARGO_PROFILE_RELEASE_") or name.endswith("_RUSTFLAGS"):
            del env[name]
    for key, value in (("IU_C_RUST", mode.avx), ("IU_FAST_CHECK", mode.checker),
                       ("IU_CUDA", mode.cuda), ("IU_CUDA_CACHE", mode.cache)):
        env[key] = str(int(value))
    env["IU_C_ROT_CACHE"] = str(int(mode.rotation_cache))
    env["IU_CUDA_LAUNCHER"] = "rust" if mode.rust_launcher else "cpp"
    if not mode.cuda:
        env["CUDA_VISIBLE_DEVICES"] = ""
    return env


def check_gpu(env):
    uuid = env.get("IU_CUDA_UUID", "")
    if (not re.fullmatch(r"GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", uuid)
            or env.get("CUDA_VISIBLE_DEVICES") != uuid):
        raise ValueError("Set CUDA_VISIBLE_DEVICES and IU_CUDA_UUID to the same full GPU UUID")
    gates = env.get("IU_CUDA_GATES")
    if not gates or not (Path(gates) / "0").is_file():
        raise ValueError("Missing shared gate file $IU_CUDA_GATES/0")
    with (Path(gates) / "0").open("r+b"):
        pass
    devices = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=uuid", "--format=csv,noheader"], text=True)
    if uuid.lower() not in devices.lower().splitlines():
        raise ValueError("The selected GPU is not listed by nvidia-smi")


def artifact(mode, env, fit=False, *, train=False):
    base = Path(env.get("IU_PERF_DIR", pgo.SOLVER / "target" / "perf")).resolve()
    base /= "train-gap1" if train else "orders-gap0"
    if mode.pgo:
        folder = base / ("all" if mode.cuda else "pgo")
        profile = (pgo.fit(folder, env, mode.cuda, train) if fit
                   else pgo.profile(folder, mode.cuda, train))
        sha = pgo.digest(profile)
        return pgo.build(folder / sha, env, train=train, use=profile), sha
    flavor = "cuda-cache" if mode.cache else ("cuda" if mode.cuda else "cpu")
    if mode.rust_launcher:
        flavor += "-rust"
    return pgo.build(base / flavor, env, train=train), None


def gpu_activity(folder):
    """Count confirmed calls. A busy GPU gate can skip the call without logging."""
    slots = compress = errors = observed = logs = 0
    for path in folder.glob("*.json.log"):
        logs += 1
        before = slots + compress
        with path.open(errors="replace") as stream:
            for line in stream:
                if "[SLOT] code=" in line:
                    if "[SLOT] code=0 " in line:
                        slots += 1
                    else:
                        errors += 1
                elif "[CUDA] n=" in line:
                    compress += 1
                elif "[CUDA] CPU fallback" in line:
                    errors += 1
        observed += (slots + compress > before)
    return dict(logs=logs, cases_with_success=observed, slot_calls=slots,
                compression_calls=compress, reported_errors=errors)


def evaluation_files(available, count, sample_seed):
    if not 1 <= count <= len(available):
        raise ValueError(f"Choose between 1 and {len(available)} evaluation cases")
    if sample_seed is None:
        return sorted(available)[::max(1, len(available) // count)][:count]
    return sorted(random.Random(sample_seed).sample(sorted(available), count))


def run_train(args, env, files):
    import bench
    from solve import v27_command

    os.environ.update(env)
    bench.train([str(args.count), str(args.threads), "--time-limit", str(args.seconds),
                 "--seed", str(args.seed)], inputs=files, output_dir=args.output,
                build=v27_command, timeout=args.seconds + 10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("build", "fit", "orders", "train"):
        sub = actions.add_parser(name)
        choices = [key for key, m in MODES.items()
                   if (name != "fit" or m.pgo) and (name != "orders" or not m.cuda)]
        sub.add_argument("mode", choices=choices)
        if name in ("fit", "build"):
            sub.add_argument("--train", action="store_true",
                             help="Build for fixed sheets (1 mm). Implicit in CUDA modes.")
        if name in ("orders", "train"):
            sub.add_argument("--output", type=Path, required=True, help="Fresh run directory")
        if name == "train":
            sub.add_argument("--count", type=int, default=20)
            sub.add_argument("--threads", type=int, default=2)
            sub.add_argument("--seconds", type=int, default=110)
            sub.add_argument("--seed", type=int, default=223)
            sub.add_argument("--sample-seed", type=int,
                             help="Sample without replacement after excluding the PGO set")
    args = parser.parse_args()
    mode = MODES[args.mode]
    env = settings(mode)
    if Path.cwd().resolve() != pgo.ROOT:
        parser.error("Run from the repository root")
    if args.action in ("train", "orders"):
        args.output = args.output.resolve()
        if args.output.exists():
            parser.error("Choose a new output directory")
    if args.action == "train":
        if min(args.seconds, args.threads, args.count) <= 0 or not 0 <= args.seed < 2**64:
            parser.error("Invalid time, thread count, sample count or seed")
        cpus = sorted(os.sched_getaffinity(0))
        if args.threads > len(cpus):
            parser.error("Requested threads exceed CPU affinity")
        excluded, available = pgo.split()
        files = evaluation_files(available, args.count, args.sample_seed)
        if mode.cuda:
            check_gpu(env)
    train = mode.cuda or args.action == "train" or getattr(args, "train", False)
    binary, profile_sha = artifact(mode, env, args.action == "fit", train=train)
    require_gap(binary, int(train))
    env["IU_TRAIN_BIN" if train else "IU_NEST_BIN"] = str(binary)
    report = dict(mode=args.mode, flags=asdict(mode), binary=str(binary),
                  binary_sha256=pgo.digest(binary), profile_sha256=profile_sha)
    report.update(action=args.action, gap_mm=int(train))
    if train:
        report["flags"]["checker"] = False  # The candidate checker applies only to orders.
    print(json.dumps(report), flush=True)
    if args.action not in ("train", "orders"):
        return
    report["completed"] = False
    try:
        if args.action == "orders":
            report.update(seed=223, seconds=90, cores=16)
            command = [sys.executable, "-B", str(pgo.ROOT / "bench.py"), "--rust-only", "--output", args.output]
            subprocess.run(command, env=env, check=True)
        else:
            report.update(seed=args.seed, seconds=args.seconds, threads=args.threads,
                          cpus=cpus, jobs=len(cpus) // args.threads, count=args.count,
                          excluded=[p.name for p in excluded], sample_seed=args.sample_seed,
                          inputs={p.name: pgo.digest(p) for p in files})
            run_train(args, env, files)
        report["completed"] = True
    finally:
        if args.output.is_dir():
            if mode.cuda:
                report["gpu"] = dict(uuid=env["IU_CUDA_UUID"], **gpu_activity(args.output))
                if not report["gpu"]["slot_calls"]:
                    print("No successful SLOT calls. This run cannot measure slots cache.",
                          file=sys.stderr)
            with (args.output / "speedup.json").open("x") as f:
                json.dump(report, f, indent=2)
                f.write("\n")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as e:
        raise SystemExit(str(e)) from e
