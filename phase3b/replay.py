"""Measure the checker on fixed, previously submitted-to-disk 3A triples.

Use thread CPU time for this single-threaded replay, wall time for real orders.
Every arm is evaluated against the unchanged uncached reference.
"""
import argparse
from collections import Counter
from hashlib import sha256
from itertools import permutations
import json
from pathlib import Path
from time import thread_time
from unittest.mock import patch

import orjson

from solver.cutting import checker


def replay(folder,out,orders,geometry):
    arms={"original":(32,checker._check_overlap),"larger":(160,checker._check_overlap)}
    if geometry:
        from phase3b.geometry import check_overlap
        arms["local"]=(160,check_overlap)
    rows=[]
    schedules=list(permutations(arms))
    for i,name in enumerate(orders):
        inp=orjson.loads(Path("data/orders",name+".json").read_bytes())
        raw=(folder/name/"30.json").read_bytes()
        items=[c["result"] for c in orjson.loads(raw)["candidates"]]
        ref=checker.Checker(inp,cache=False)
        truth=[ref.check(item,rotation="free") for item in items]
        if len(items)!=3 or not all(r["valid"] for r in truth):
            raise ValueError(f"Missing valid input at {name}")
        times={}
        for arm in schedules[i%len(schedules)]:
            capacity,fn=arms[arm]
            stats=Counter()
            subject=checker.Checker(inp,cache_capacity=capacity,cache_stats=stats)
            rounds=[]
            with patch.object(checker,"_check_overlap",fn):
                for rep in range(3):
                    stats.clear()
                    t=thread_time()
                    result=[subject.check(item,rotation="free") for item in items]
                    seconds=thread_time()-t
                    if result!=truth:
                        raise ValueError(f"{name} {arm} changed a score or validity")
                    rounds.append(dict(seconds=seconds,hits=stats["check_cache_hits"],
                                       misses=stats["check_cache_misses"],key_bytes=subject._cache_bytes))
            times[arm]=rounds
        rows.append(dict(order=name,sha256=sha256(raw).hexdigest(),arms=times))
        print(name,*(f"{k} {sum(e['seconds'] for e in v):.4f}" for k,v in times.items()),flush=True)
    summary={}
    for arm in arms:
        groups=[r["arms"][arm] for r in rows]
        summary[arm]=dict(cold_s=sum(g[0]["seconds"] for g in groups),
                          hot_s=sum(r["seconds"] for g in groups for r in g[1:]),
                          hot_misses=sum(r["misses"] for g in groups for r in g[1:]),
                          all_s=sum(r["seconds"] for g in groups for r in g))
    print(summary)
    out.write_text(json.dumps(dict(results=rows,summary=summary),indent=2)+"\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--geometry",action="store_true")
    parser.add_argument("--orders",nargs="+")
    args=parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output")
    names=args.orders or sorted(p.stem for p in Path("data/orders").glob("*.json"))
    replay(args.folder,args.output,names,args.geometry)
