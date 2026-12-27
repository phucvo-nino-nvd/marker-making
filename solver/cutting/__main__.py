"""Offline CLI and isolated web worker. Never mix report metadata into the export."""
import argparse
import json
import os
import signal
import sys
import tempfile
import orjson
from pathlib import Path

for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[key] = "1"
os.environ["RAYON_NUM_THREADS"] = "2"

from .periodic import Options
from .solver import solve


def dump(path, value):
    # A fixed ".part" name could overwrite another CLI input or an archive.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(orjson.dumps(value))
            stream.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def run():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--report", type=Path, help="Full candidates, proposed limits and metrics")
    p.add_argument("--seed-report", type=Path, help="Checked starter report for a free CPU order")
    p.add_argument("--bands", type=Path, action="append", default=[],
                   help="Reuse proposals for this order from JSONL (repeatable)")
    p.add_argument("--save-bands", type=Path, help="Save proposals to a new JSONL file")
    p.add_argument("--uniform-seams", action="store_true", help="Use the R5 uniform seam cost")
    p.add_argument("--workers", type=int, default=2, help="Periodic search workers (1 to 32)")
    p.add_argument("--task", choices=["order", "marker"], default="order")
    p.add_argument("--mix", type=json.loads, help='One marker, e.g. \'{"S":1,"L":2}\'')
    p.add_argument("--rotation", choices=["free", "fixed", "set", "any"], default="free")
    p.add_argument("--seconds", type=float, default=15)
    p.add_argument("--seed", type=int, default=223)
    p.add_argument("--device", choices=["cpu", "gpu"], default="cpu")
    p.add_argument("--max-sets", type=int)
    p.add_argument("--max-layers", type=int)
    p.add_argument("--max-length-mm", type=float)
    p.add_argument("--request", action="store_true", help="Read web request, write full response")
    args = p.parse_args()
    files = (args.input, args.output, args.report, args.seed_report, args.save_bands, *args.bands)
    paths = [q.resolve() for q in files if q]
    if len(paths) != len(set(paths)):
        p.error("Choose distinct input and output paths")
    if args.save_bands and args.save_bands.exists():
        p.error("--save-bands must be a new file")
    data = json.loads(args.input.read_text(encoding="utf-8-sig"))
    seed_report = None
    if args.request:
        if args.seed_report or args.workers != 2 or args.bands or args.save_bands or args.uniform_seams:
            p.error("Periodic search options are for offline use")
        req = data
    else:
        if args.seed_report:
            seed_report = json.loads(args.seed_report.read_text(encoding="utf-8-sig"))
            if not isinstance(seed_report, dict):
                p.error("Expected a JSON object in the seed report")
        req = dict(input=data, task="marker" if args.mix is not None else args.task, mix=args.mix,
                   seconds=args.seconds, rotation=args.rotation, device=args.device, seed=args.seed,
                   limits=dict(max_sets=args.max_sets, max_layers=args.max_layers,
                               max_length_mm=args.max_length_mm))

    def write(response):
        if args.request:
            dump(args.output, response)
        else:
            dump(args.output, response["candidates"][response["best"]]["result"])
        if args.report:
            dump(args.report, response)

    options = Options(seed_report=seed_report, workers=args.workers, bands=tuple(args.bands),
                      save_bands=args.save_bands, uniform_seams=args.uniform_seams)
    result = solve(req, publish=write, options=options)
    write(result)
    if not args.request:
        s = result["candidates"][0]["score"]
        print(json.dumps(dict(valid=True, engine=result["engine"], nest_markers=result["nest_markers"],
                              nest_used=result["candidates"][0]["nest_used"],
                              utilization_pct=s["utilization_pct"],
                              length_mm=s["length_mm"], elapsed_s=s["elapsed_s"],
                              limits=result["limits"], alternatives=len(result["candidates"]),
                              warnings=result["warnings"]), ensure_ascii=False))


def cancel_worker(signum, frame):
    # Unwind the portfolio's finally block before leaving the web worker.
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, cancel_worker)
    try:
        run()
    except (ValueError, TypeError, LookupError, ArithmeticError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
