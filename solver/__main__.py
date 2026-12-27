import time
ENTRY_TIME = time.monotonic()

import argparse
import json
import os
import sys
import orjson
from pathlib import Path

for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[key] = "1"

from .solver import solve


def dump(path, value):
    tmp = path.with_suffix(path.suffix+".part")
    tmp.write_bytes(orjson.dumps(value))
    tmp.replace(path)


def run():
    p = argparse.ArgumentParser(description="Solve a finals cutting plan")
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--report", type=Path, help="Full candidates, proposed limits and metrics")
    p.add_argument("--task", choices=["order", "marker"], default="order")
    p.add_argument("--mix", type=json.loads, help='One marker, e.g. \'{"S":1,"L":2}\'')
    p.add_argument("--rotation", choices=["free", "fixed", "set", "any"], default="free")
    p.add_argument("--seconds", type=float, default=15)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--device", choices=["cpu"], default="cpu")
    p.add_argument("--large-sets", action="store_true",
                   help="Try larger set counts and row compression for full orders (build with ./build-finals.sh --large-sets)")
    p.add_argument("--max-sets", type=int)
    p.add_argument("--max-layers", type=int)
    p.add_argument("--max-length-mm", type=float)
    p.add_argument("--request", action="store_true", help="Read web request, write full response")
    args = p.parse_args()
    paths = [q.resolve() for q in (args.input, args.output, args.report) if q]
    if len(paths) != len(set(paths)):
        p.error("Choose distinct paths for input, output and report")
    data = json.loads(args.input.read_text(encoding="utf-8-sig"))
    if args.request:
        req = data
    else:
        req = dict(input=data, task="marker" if args.mix is not None else args.task, mix=args.mix,
                   seconds=args.seconds, rotation=args.rotation, device=args.device, seed=args.seed,
                   limits=dict(max_sets=args.max_sets, max_layers=args.max_layers,
                               max_length_mm=args.max_length_mm))

    if args.large_sets:
        req["large_sets"] = True

    def write(response):
        if args.request:
            dump(args.output, response)
        else:
            dump(args.output, response["candidates"][response["best"]]["result"])
        if args.report:
            dump(args.report, response)

    started = float(os.getenv("FINAL_JOB_START", ENTRY_TIME)) if args.request else ENTRY_TIME
    result = solve(req, publish=write, start=started)
    write(result)
    if not args.request:
        s = result["candidates"][0]["score"]
        print(json.dumps(dict(valid=True, utilization_pct=s["utilization_pct"],
                              length_mm=s["length_mm"], elapsed_s=s["elapsed_s"],
                              limits=result["limits"], alternatives=len(result["candidates"]),
                              warnings=result["warnings"]), ensure_ascii=False))


if __name__ == "__main__":
    try:
        run()
    except (ValueError, TypeError, LookupError, ArithmeticError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
