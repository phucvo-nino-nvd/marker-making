"""Time to a matched 4A score, using publication clocks relative to each invocation."""
import argparse
import json
from math import isclose
from pathlib import Path
from statistics import median

from phase3b.audit_results import pooled_hit
from phase4c.cli.compare import combine


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("roots", nargs="+", type=Path)
    cli.add_argument("--output", required=True, type=Path)
    opt = cli.parse_args()
    matched = combine(opt.roots)
    budget = matched["seconds"]
    detail, data = {}, {}
    for root in opt.roots:
        m = json.loads((root/"manifest.json").read_bytes())
        seed = m["seed"]
        results = matched["runs"][seed]
        ref = results["finish"]
        hits = {}
        for name in results:
            streams = {}
            for order in m["orders"]:
                path = root/name/str(seed)/"finish"/order/"trace.json"
                t = json.loads(path.read_bytes())
                snapshots = [e for e in t["events"] if e["n"] == 3 and e["s"] <= budget]
                if not snapshots or snapshots[-1] != t["checkpoints"][str(budget)]:
                    raise ValueError(f"Trace changed for {order}")
                streams[order] = snapshots
            for k in ("85","86","87"):
                if pooled_hit(streams,int(k)) != results[name]["hit_s"][k]:
                    raise ValueError(f"Inconsistent T{k} {name} {seed}")
            hits[name] = pooled_hit(streams,ref["u"])
        if hits["finish"] is None or hits["finish"] > budget:
            raise ValueError("Control failed to reproduce itself")
        for name, elapsed in hits.items():
            if elapsed is None and results[name]["u"] > ref["u"] and not isclose(results[name]["u"],ref["u"]):
                raise ValueError("Improvement without crossing")
            data.setdefault(name,[]).append(None if elapsed is None else hits["finish"]/elapsed)
        detail[seed] = dict(reference_u=ref["u"], first_s=hits)
    answer = dict(seconds=budget, details=detail, ratios={
        k:dict(paired=v, reached=sum(x is not None for x in v),
               median=median(v) if all(x is not None for x in v) else None)
        for k,v in data.items()})
    with opt.output.open("x") as f:
        json.dump(answer,f,indent=2,allow_nan=False)
        f.write("\n")
    print(json.dumps(answer))


if __name__ == "__main__":
    main()
