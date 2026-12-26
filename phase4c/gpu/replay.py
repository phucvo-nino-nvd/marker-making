"""Fixed-work integration check. One Python process and one explicitly assigned GPU."""
import argparse
from collections import Counter
import ctypes as ct
import json
import os
from pathlib import Path
from unittest.mock import patch
from order_profile.native_replay import marker
from phase3a import energy_replay as core
from solver.cutting import native

FIELDS = ("attempts","success","fallback","errors","profiles","h2d_bytes","d2h_bytes","gpu_us")


def gpu_stats(instance):
    fn = instance.lib.iu_gpu_stats
    fn.argtypes = [ct.c_void_p, ct.POINTER(ct.c_uint64)]
    fn.restype = ct.c_int
    values = (ct.c_uint64*len(FIELDS))()
    if fn(instance.ptr, values) != 1:
        raise RuntimeError("Failed to read GPU counters")
    return dict(zip(FIELDS, values))


def sample(folder, libraries, options, offset):
    data = marker(folder, options.checkpoint)
    refs = {}
    stock = native.Native

    def capture(order):
        instance = stock(order)
        if native.LIB == libraries["gpu"]:
            refs["gpu"] = instance
        return instance

    key = dict(order=folder.name, checkpoint_s=options.checkpoint,
               cpu=sorted(os.sched_getaffinity(0)), seed=options.seed, style=14)
    with patch.object(native, "Native", capture):
        row = core.run_sample(libraries, data, key, options.repeats, offset)
    row["gpu"] = gpu_stats(refs["gpu"])
    row["relative_to_packed"] = row["arms"]["packed"]["median_s"] / row["arms"]["gpu"]["median_s"]
    return row


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--cpu-libs", type=Path, required=True, help="phase4c.replay --arms cpu next output/lib")
    cli.add_argument("--gpu-lib", type=Path, required=True, help="GPU library built with --pack --replay, or --pack --no-pairs for timing")
    cli.add_argument("--no-pairs", action="store_true", help="Timing-only binary, compare three counters and require all cases feasible")
    cli.add_argument("--checkpoint", type=int, default=90)
    cli.add_argument("--seed", type=int, default=223)
    cli.add_argument("--repeats", type=int, default=4)
    cli.add_argument("--orders", nargs="+")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    devices = os.environ.get("CUDA_VISIBLE_DEVICES", "")
    if not devices or "," in devices or len(os.sched_getaffinity(0)) != 1:
        cli.error("Assign one GPU with CUDA_VISIBLE_DEVICES and one CPU with taskset")
    folders = sorted(f for f in args.root.iterdir() if f.is_dir())
    if args.orders:
        by_name = {p.name:p for p in folders}
        folders = [by_name[name] for name in args.orders]
    if args.output.exists() or not folders or args.repeats < 2 or not 0 <= args.seed < 2**63:
        cli.error("Need fresh output, input folders, repeats >= 2 and a valid seed")
    core.LEVELS = 48
    if args.no_pairs:
        # Leave COUNTERS in its original order while decoding the native array.
        # The CPU reference must still agree with the packed CPU on all fields.
        if not (args.gpu_lib.is_file() and args.gpu_lib.stat().st_size):
            cli.error("Missing timing library")
    libraries = dict(scalar=args.cpu_libs.resolve()/"scalar.so",
                     packed=args.cpu_libs.resolve()/"next.so", gpu=args.gpu_lib.resolve())
    digests = {k:core.sha(f.read_bytes()) for k,f in libraries.items()}
    if len(set(digests.values())) != 3:
        raise RuntimeError("Expected three distinct builds")
    rows, counters = [], Counter()
    for index, folder in enumerate(folders):
        row = sample(folder, libraries, args, index)
        if args.no_pairs:
            ref = row["arms"]["scalar"]["warm"]
            gpu = row["arms"]["gpu"]
            comparable = [k for k in core.COUNTERS if k != "pairs"]
            row["timing_work_equal"] = all(
                all(v[k] == ref[k] for k in comparable) and v["code"] == 1 and v["checker_valid"]
                for v in [gpu["warm"], *gpu["timed"]])
            row["matched"] = bool(row["feasible"] and row["timing_work_equal"] and gpu["output_equal"]
                                  and row["arms"]["scalar"]["matched"] and row["arms"]["packed"]["matched"])
        counters.update(row["gpu"])
        rows.append(row)
        print(folder.name, row["matched"], row["feasible"], row["gpu"]["success"],
              row["gpu"]["errors"], round(row["relative_to_packed"],4), flush=True)
        if not row["matched"] or row["gpu"]["errors"]:
            break
    good = [r for r in rows if r["matched"] and r["feasible"]]
    active = [r for r in good if r["gpu"]["success"] > 0]
    def summary(records):
        result = core.aggregate(records,libraries)
        if records:
            arms = result["arms"]
            result["gpu_vs_packed"] = arms["packed"]["seconds"]/arms["gpu"]["seconds"]
        return result
    report = dict(settings=vars(args), levels=core.LEVELS, sha256=digests, samples=rows,
                  counters=dict(counters), matched=sum(r["matched"] for r in rows),
                  summary=summary(good), active=summary(active))
    with args.output.open("x") as out:
        json.dump(report, out, indent=2, allow_nan=False, default=str)
        out.write("\n")
    print(json.dumps(report["summary"]))
    if not active or report["matched"] != len(folders) or counters["errors"]:
        raise SystemExit("No GPU work, incomplete replay or validation failed")


if __name__ == "__main__":
    main()
