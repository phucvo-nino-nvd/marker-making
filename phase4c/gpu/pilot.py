"""Build a private instrumented copy of style 14 and replay checked markers."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from order_profile.native_replay import LEVELS, SRC, marker
from solver.cutting.native import Native


HERE = Path(__file__).resolve().parent
FLAGS = ["-std=c++17", "-O3", "-DNDEBUG", "--fmad=false",
         "-Xcompiler=-ffp-contract=off", "-arch=sm_80"]


def build(temp, flags):
    # Fail on header drift. Observe both the coarse sweep and its local refinement.
    hooks = {
        "struct Insertion {": '#include "capture.hpp"\nstruct Insertion {',
        "            for (int i=0; i<=levels; ++i)":
            "            auto* batch = pilot_begin(obs,events,h,W,levels,weight,top,"
            "shape,cost,best,free_turn,t);\n            for (int i=0; i<=levels; ++i)",
        "            for (double y:events) probe(y);":
            "            for (double y:events) probe(y);\n"
            "            if (batch) batch->finish(cost,best);",
        "                    probe(std::min(W-h.y,y+stride));\n                }\n            }":
            "                    probe(std::min(W-h.y,y+stride));\n                }\n            }\n"
            "            if (batch) batch->after_refine(cost,best);",
    }
    fingerprint = hashlib.sha256()
    for stem in ("profile", "place", "relax", "assign", "improve"):
        path = SRC / f"{stem}.hpp"
        source = path.read_text(encoding="utf-8")
        fingerprint.update(source.encode())
        if stem == "place":
            for anchor, replacement in hooks.items():
                if source.count(anchor) != 1:
                    raise RuntimeError(f"Cannot locate unique capture point {anchor!r}")
                source = source.replace(anchor, replacement)
        (temp / path.name).write_text(source, encoding="utf-8")
    exe = temp / "pilot"
    subprocess.run(["nvcc", *flags, "-I", str(temp), "-I", str(HERE),
                    str(HERE / "pilot.cu"), "-o", str(exe)], check=True)
    return exe, fingerprint.hexdigest()


def payload(folder, args):
    meta, order, _, _, items, initial = marker(folder, args.checkpoint)
    if len(items) != len(initial) or order.rotation != "free":
        raise ValueError("Expected a complete free-rotation marker")
    # Reuse the solver's encoding without loading its shared object.
    native = Native.__new__(Native)
    native.order = order
    rows = [[order.width, len(order.shapes), len(items), args.seed, args.levels, args.repeats]]
    for shape in order.shapes:
        rows.append([len(shape.points), *(v for point in shape.points for v in point)])
    rows.append(native.encode(items))
    rows.extend(item.lock or pose for item, pose in zip(items, initial))
    return meta, "".join(" ".join(map(str, row)) + "\n" for row in rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--checkpoint", type=int, default=30)
    parser.add_argument("--seed", type=int, default=223)
    parser.add_argument("--levels", type=int, default=LEVELS, help="style 14 iterations")
    parser.add_argument("--paired", action="store_true",
                        help="also benchmark complete per-item sweeps with CPU refinement")
    parser.add_argument("--repeats", type=int, choices=(3, 5, 7, 9), default=5)
    args = parser.parse_args()
    if not 0 <= args.seed < 2**64 or args.levels < 1 or args.checkpoint < 1:
        parser.error("Expected uint64 seed, positive levels and positive checkpoint")
    flags = FLAGS + (["-DPILOT_PAIRED"] if args.paired else [])
    with TemporaryDirectory(prefix="phase4c-gpu-") as tmp:
        exe, digest = build(Path(tmp), flags)
        for folder in args.folders:
            meta, data = payload(folder, args)
            result = subprocess.run([str(exe)], input=data, text=True, check=True,
                                    stdout=subprocess.PIPE, timeout=180)
            row = dict(order=folder.name, marker=meta, checkpoint=args.checkpoint,
                       seed=args.seed, style=14, levels=args.levels, repeats=args.repeats,
                       native_sha256=digest, flags=flags, paired=args.paired,
                       **json.loads(result.stdout))
            print(json.dumps(row, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
