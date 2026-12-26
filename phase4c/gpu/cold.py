"""Cold order comparison. Hold a single GPU lease across the paired waves."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic


def child():
    # Phase 3B retains the CPU planner, including the one-thread Rust child.
    # Only the native style-14 implementation can dispatch to the assigned GPU.
    from solver.cutting import native
    registered = []

    class Observed(native.Native):
        def __init__(self, order):
            super().__init__(order)
            registered.append(self)

    native.Native = Observed
    from phase3b.case import main
    main()
    if os.environ["PHASE4C_NATIVE"] == "gpu":
        from phase4c.gpu.replay import gpu_stats
        data = [gpu_stats(instance) for instance in registered]
        (Path(sys.argv[1])/"dispatch.json").write_text(json.dumps(data)+"\n")


def main():
    from phase3a.paired import child_env, sha
    from phase3b.review import use_reference
    from phase4a.audit import inspect
    from phase4c.build import validate
    from solver.cutting.device import lease
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--order", default="IN51")
    parser.add_argument("--seeds", type=int, nargs="+", default=[223,317])
    parser.add_argument("--seconds", type=int, default=45)
    parser.add_argument("--cores", type=int, nargs=2, required=True)
    args = parser.parse_args()
    if (args.order not in {p.stem for p in Path("data/orders").glob("*.json")}
            or len(set(args.cores)) != 2 or not set(args.cores) <= os.sched_getaffinity(0)
            or not 1 <= args.seconds <= 600 or len(set(args.seeds)) != len(args.seeds)):
        parser.error("Expected an existing order, two distinct allowed CPUs and valid seeds/budget")
    pair = ",".join(map(str,args.cores))
    info = json.loads(args.metadata.read_bytes())
    packed = Path("pairs4c/next").resolve()
    validate(packed)
    cuda = Path(info["path"]).parent
    if (sha(cuda/"libcutting.so") != info["sha256"] or info["replay"]
            or sha(cuda/"libpopulation.so") != info["population"]["sha256"]
            or "-DIU_C_PACK" not in info["cpu"] or "-DIU_GPU_NO_PAIRS" in info["cpu"]):
        raise ValueError("Expected the full matching PACK + CUDA pair")
    args.output.mkdir(parents=True, exist_ok=False)
    use_reference(Path("original/checker.py"))
    rows = []
    with lease() as device:
        for i, seed in enumerate(args.seeds):
            for tag in ("packed","gpu")[::(-1 if i%2 else 1)]:
                root = args.output/tag
                target = root/str(seed)/"finish"/args.order
                target.mkdir(parents=True, exist_ok=False)
                env = child_env("finish", target, None)
                env.update(CUTTING_LIB_DIR=str(cuda if tag=="gpu" else packed), IU_C_RUST="1",
                           PHASE4C_NATIVE=tag, CUDA_VISIBLE_DEVICES=device["uuid"] if tag=="gpu" else "")
                cmd = ["taskset", "-c", pair, sys.executable, "-B", "-m", "phase4c.gpu.cold",
                       str(target), "finish", args.order, str(seed), str(args.seconds)]
                with (target/"stderr.log").open("w") as log:
                    start = monotonic()
                    env["ORDER_PROFILE_REQUEST"] = str(start)
                    subprocess.run(cmd, env=env, check=True, timeout=args.seconds+60, stderr=log,
                                   stdout=subprocess.DEVNULL)
                    wall = monotonic()-start
                tr = json.loads((target/"trace.json").read_bytes())
                job = dict(seed=seed, order=args.order, variant="finish", exit_s=wall, gpu=0,
                           cores=pair, first3=tr["first3_wall_s"], last=tr["last_write_s"],
                           u=tr["checkpoints"][str(args.seconds)]["u"])
                row, _ = inspect((root, job, args.seconds))
                row.update(native=tag, cores=pair, budget=args.seconds, rust=True)
                if tag == "gpu":
                    counters = json.loads((target/"dispatch.json").read_bytes())
                    if not sum(c["success"] for c in counters) or any(c["errors"] for c in counters):
                        raise RuntimeError("Missing GPU work or device error")
                    row.update(dispatch=counters, accelerator=device["name"])
                rows.append(row)
                print(seed, tag, row["u"], wall, row["verified"], flush=True)
                (args.output/"audit.json").write_text(json.dumps(rows,indent=2)+"\n")


if __name__ == "__main__":
    if "PHASE4C_NATIVE" in os.environ:
        child()
    else:
        main()
