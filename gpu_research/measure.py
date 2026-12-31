"""Prepare a fixed real-batch corpus and measure fatbins on the same device."""
import argparse
import hashlib
import json
import statistics as st
import subprocess
import sys
from pathlib import Path

root = Path(".gpu")
data = root / "results"
p = argparse.ArgumentParser()
p.add_argument("name")
p.add_argument("--confirm", action="store_true")
p.add_argument("--slots", default="slots")
p.add_argument("--compress", default="warp,update,combined")
p.add_argument("--steps", type=int, default=256)
p.add_argument("--repeat", type=int, default=5)
a = p.parse_args()
dest = data / a.name
dest.mkdir()
base = "baseline"
stage = "confirmation" if a.confirm else "screen"
def record(name, row):
    with (dest / (name + ".jsonl")).open("a") as f:
        print(json.dumps(row,allow_nan=False),file=f)
def execute(cmd, codes=(0,)):
    print(" ".join(map(str,cmd)),flush=True)
    r = subprocess.run(cmd,text=True,stdout=subprocess.PIPE)
    if r.returncode not in codes:
        raise RuntimeError(str(r.returncode) + " " + r.stdout[-500:])
    return [json.loads(s) for s in r.stdout.splitlines()]

def run(kind,variants,cases):
    if not variants:
        return
    corpus = dest / "corpus" / kind
    corpus.mkdir(parents=True)
    for group,case in cases:
        src = data / ("cap_" + group) / "r001" / "A" / case / "capture"
        fixture = sorted(src.glob(kind+"-*.iug"))[0]
        name = group+"-"+case+"-"+kind+".iug"
        (corpus / name).symlink_to(fixture.resolve())
        record("fixtures",dict(file=name,source=str(fixture),sha256=hashlib.sha256(fixture.read_bytes()).hexdigest()))
    def wave(variant,block,n,steps,plain=True):
        out = dest / "raw" / kind / str(block) / variant
        cmd = [root/"bin/replay","--input",corpus,"--fatbins",root/"fatbins"/variant,
               "--out",out,"--warmup","1","--repeat",str(n)]
        if kind=="compress":
            cmd.extend(["--steps",str(steps)])
        if plain:
            cmd.append("--plain")
        rows=execute(cmd)
        assert len(rows)==len(cases)*n
        for row in rows:
            assert row["kind"]==kind
            record("timings",dict(row,stage=stage if block>=0 else ("profile" if block==-1 else "one-step"),variant=variant,block=block))
        print(kind,block,variant,"median ms",round(st.median(x["total_ms"] for x in rows),4),flush=True)
    def check(block,variant):
        dr = dest / "raw" / kind / str(block)
        cmd=[sys.executable,"gpu_research/harness/compare.py",dr/base,dr/variant]
        if variant==base:
            cmd.extend(["--reference-repeat","0"])
        rows = execute(cmd,(0,1))
        expected={f"{f.name}.{i}.bin" for f in corpus.glob("*.iug")
                  for i in range(3 if block==-2 else a.repeat)}
        if len(rows)!=len(expected) or {r["file"] for r in rows}!=expected:
            raise RuntimeError("missing, duplicated or incomplete replay comparisons")
        for row in rows:
            record("comparisons",dict(row,stage="one-step" if block==-2 else stage,variant=variant,block=block))
        print("agreement",sum(x["ok"] for x in rows),len(rows),flush=True)
        if kind=="slots" and not all(r["byte_equal"] for r in rows):
            raise RuntimeError("slot outputs differ")
    wave(base,-1,2,a.steps,False)
    if kind=="compress":
        for variant in [base]+variants:
            wave(variant,-2,3,1)
            check(-2,variant)
    order = [base]+variants
    for block,seq in enumerate([order,order[::-1]]):
        for variant in seq:
            wave(variant,block,a.repeat,a.steps)
        for variant in order:
            check(block,variant)

if a.confirm:
    slots=[("multi","000015"),("multi","000102"),("multi","000748"),("single","000002")]
    comp=[("multi","000068"),("single","000002")]
else:
    slots=[("multi",x) for x in ("000002","000003","000290","000000","000068")]
    comp=[("multi",x) for x in ("000002","000003","000290")]
run("slots",list(filter(None,a.slots.split(","))),slots)
run("compress",list(filter(None,a.compress.split(","))),comp)
