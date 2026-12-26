"""Use a validated 4C pair with the 4A finish strategy and standard JSON export."""
from time import monotonic

start = monotonic()

import argparse
import os
from pathlib import Path
import sys

from phase4c.build import MODES, validate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--seed", type=int, default=223)
    parser.add_argument("--native", choices=MODES, default="stock")
    parser.add_argument("--rust-avx", action="store_true")
    args = parser.parse_args()
    directory = Path("pairs4c") / args.native
    validate(directory)
    if not os.access("solver/target/release/strip", os.X_OK):
        parser.error("Build the release strip binary first")
    # Bind the shared libraries before the first import of solver.cutting.
    os.environ.update(CUTTING_LIB_DIR=str(directory.resolve()),
                      IU_C_RUST="1" if args.rust_avx else "0")
    from phase3b import order
    from solver.cutting.native import LIB_DIR
    if LIB_DIR != directory.resolve():
        raise RuntimeError("Native library directory changed")
    print(f"4C native={args.native} rust_avx_requested={args.rust_avx}",file=sys.stderr)
    sys.argv = [sys.argv[0], str(args.input), str(args.output), "--seconds", str(args.seconds),
                "--seed", str(args.seed), "--mode", "finish"]
    if args.report:
        sys.argv.extend(["--report",str(args.report)])
    order.REQUEST_START = start
    order.main()


if __name__ == "__main__":
    main()
