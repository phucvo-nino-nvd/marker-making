"""Offline CPU order with opt-in 3B, 3C and 4A flags. Keep the normal export format."""
from time import monotonic

REQUEST_START = monotonic()

import argparse
import os
from pathlib import Path

for name in ("OMP_NUM_THREADS","MKL_NUM_THREADS","NUMEXPR_NUM_THREADS","OPENBLAS_NUM_THREADS"):
    os.environ[name]="1"
os.environ.update(RAYON_NUM_THREADS="2",CUDA_VISIBLE_DEVICES="")

import orjson
from solver.cutting.__main__ import dump
from solver.cutting.solver import solve
from phase3c import MODES, flags
from solver.cutting.search4 import MODES as RESEARCH


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input",type=Path)
    cli.add_argument("output",type=Path)
    cli.add_argument("--report",type=Path)
    cli.add_argument("--seconds",type=int,default=30)
    cli.add_argument("--seed",type=int,default=223)
    cli.add_argument("--mode",choices=("pair","duet","check","both")+MODES+tuple(RESEARCH),default="both")
    args=cli.parse_args()
    targets=[args.output]+([args.report] if args.report else [])
    files = targets + [p.with_suffix(p.suffix+".part") for p in targets]
    if not 1<=args.seconds<=600 or len({p.resolve() for p in [args.input,*files]})!=1+len(files):
        cli.error("Use distinct paths and 1 to 600 seconds.")
    if any(p.exists() or p.is_symlink() or not p.parent.is_dir() for p in files):
        cli.error("Use new output files in an existing directory.")
    req=dict(input=orjson.loads(args.input.read_bytes()),task="order",rotation="free",device="cpu",
             seconds=args.seconds,seed=args.seed,profile_pair=True,
             profile_duet=args.mode in ("duet","both"),profile_check=args.mode in ("check","both"))
    if args.mode in MODES:
        req.update(flags(args.mode))
    elif args.mode in RESEARCH:
        req.update(flags("overlap"), search4=args.mode)

    def publish(r):
        dump(args.output,r["candidates"][r["best"]]["result"])
        if args.report:
            dump(args.report,r)

    result=solve(req,publish=publish,start=REQUEST_START if req["profile_duet"] else None)
    publish(result)
    best=result["candidates"][result["best"]]["score"]
    print(orjson.dumps(dict(mode=args.mode,seed=args.seed,valid=best["valid"],
                            alternatives=len(result["candidates"]),u=best["utilization_pct"],
                            length_m=best["length_mm"]/1000,write_s=monotonic()-REQUEST_START,
                            warnings=result["warnings"])).decode())


if __name__=="__main__":
    main()
