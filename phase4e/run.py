"""One opt-in CPU arm with the usual competition result and optional triple."""
from time import monotonic

start = monotonic()

import argparse
import os
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--seed", type=int, default=223)
    parser.add_argument("--arm", required=True)
    args = parser.parse_args()
    for name in list(os.environ):
        if name.startswith(("IU_B_", "IU_C_", "IU_D_", "IU_E_", "IU_CUDA", "PHASE4E_")):
            del os.environ[name]
    os.environ.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1",
                      NUMEXPR_NUM_THREADS="1", RAYON_NUM_THREADS="2", CUDA_VISIBLE_DEVICES="")
    from phase4e.campaign import checked_pairs, config
    cfg = config(args.arm)
    if cfg["gpu"]:
        parser.error("Use phase4e.campaign for CUDA with per-device locks")
    if not os.access("solver/target/release/strip", os.X_OK):
        parser.error("Build the release strip binary first")
    checked_pairs({args.arm: cfg})
    directory = Path(cfg["lib"]).resolve()
    os.environ.update(CUTTING_LIB_DIR=str(directory), IU_C_RUST="1", **cfg["flags"])
    from phase3b import order
    from solver.cutting.native import LIB_DIR
    if LIB_DIR != directory:
        raise RuntimeError("Wrong native pair loaded")
    print(f"4E arm={args.arm}", file=sys.stderr)
    sys.argv = [sys.argv[0], str(args.input), str(args.output), "--seconds", str(args.seconds),
                "--seed", str(args.seed), "--mode", "finish"]
    if args.report:
        sys.argv.extend(["--report", str(args.report)])
    order.REQUEST_START = start
    order.main()


if __name__ == "__main__":
    main()
