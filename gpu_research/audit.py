"""Recompute the GPU evidence from captured bytes and saved layouts. Run from repository root."""
import argparse, collections, hashlib, json, math, re, sys
from pathlib import Path
from statistics import median
from harness.compare import compare

def load(file):
    return [json.loads(r) for r in file.read_text().splitlines() if r.strip()]
def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()
def validate_layout(dataset,run,r):
    from checker import check_file
    source=json.loads((dataset/f"set_{r['case']}.json").read_text())
    out=check_file(source,run/r["solution"])
    assert out["valid"] and r["checker_valid"] and r["valid"] and r["status"]=="SUCCESS" and r["exit_code"]==0
    assert r["n"]==out["n"] and math.isclose(r["WA"],out["WA"],abs_tol=1e-4)
    assert r["elapsed"]<=r["timeout"] and r["seed"]==223 and r["budget"]==290
    if "watchdog" in r:
        assert ("watchdog=1" in (run/r["solution"]).with_name("stdout.log").read_text())==r["watchdog"]
        assert Path(r["binary"]).name=={"A":"baseline","B":"cache"}[r["variant"]]
    else:
        assert Path(r["binary"]).name=="capture"

def events(rows,folder):
    def med(x): return median(x) if x else None
    slots=[x for r in rows for x in r["slot"] if x["code"]==0]
    cuda=[x for r in rows for x in r["cuda"]]
    log="\n".join((folder/r["log"]).read_text(errors="replace") for r in rows)
    assert log.count("[SLOT] code=")==sum(len(r["slot"]) for r in rows)
    assert log.count("[CUDA] n=")==len(cuda)
    result=dict(solves=len(rows),duration_s=sum(r["elapsed"] for r in rows),
                n=sum(r["n"] for r in rows),waste_mm2=sum(r["WA"] for r in rows),
                watchdog=sum(int(r["watchdog"]) for r in rows) if all("watchdog" in r for r in rows) else None,
                attempted=sum(r["counts"]["gpu_attempts"] for r in rows),
                fallback=sum(len(r["fallback"]) for r in rows),
                verified=sum(len(r["verified"]) for r in rows),
                saved=sum(x.get("saved") is True for r in rows for x in r["verified"]),
                slot_fail=sum(len(r["slot"]) for r in rows)-len(slots),
                no_gpu=[r["case"] for r in rows if not r["counts"]["gpu_completed"]])
    for kind,items,key in [("slots",slots,"setup"),("compress",cuda,"setup_ms")]:
        result[kind]=dict(calls=len(items),setup_ms=med([x[key] for x in items]),
           total_ms=med([x["ms"] for x in items]),post_setup_ms=med([x["ms"]-x[key] for x in items]),
           sum_setup_ms=sum(x[key] for x in items),sum_ms=sum(x["ms"] for x in items))
    result["gpu_call_pct"]=100*(result["slots"]["sum_ms"]+result["compress"]["sum_ms"])/(1000*result["duration_s"])
    result["slot_post_setup_pct"]=100*(result["slots"]["sum_ms"]-result["slots"]["sum_setup_ms"])/(1000*result["duration_s"])
    if "LEASE" in log:
        result["gate"]=dict(success=log.count("[LEASE] acquired=true"),unavailable=log.count("[LEASE] acquired=false"),
            lock_failed=log.count("[LEASE] lock_failed=true"),timed=log.count("[LEASE] kind="),
            logged_held_ms=sum(map(float,re.findall(r"held_ms=([0-9.]+)",log))))
    return result

def paired(rows):
    join={}
    for r in rows:
        key=(r["case"],r["round"],r["seed"],r["cpus"],r["budget"],r["timeout"])
        pair=join.setdefault(key,{})
        assert r["variant"] not in pair
        pair[r["variant"]]=r
    delta=collections.Counter()
    changes=[]
    matched=[]
    for key,pair in join.items():
        a,b=pair["A"],pair["B"]
        diff=b["n"]-a["n"]
        delta["win" if diff>0 else "loss" if diff<0 else "tie"]+=1
        if diff: changes.append([key[0],a["n"],b["n"]])
        ga,gb=collections.defaultdict(list),collections.defaultdict(list)
        for row,group in [(a,ga),(b,gb)]:
            for x in row["slot"]:
                if x["code"]==0 and x["parts"]==x["processed"]:
                    group[tuple(x[k] for k in ("at","parts","cells","layouts","processed","workspace"))].append(x["ms"]-x["setup"])
        for shape in ga.keys() & gb.keys():
            if min(ga[shape])>0 and min(gb[shape])>0:
                matched.append(median(ga[shape])/median(gb[shape]))
    return dict(pairs=len(join),**delta,changes=changes,matched_slot_groups=len(matched),
                matched_slot_ratio=median(matched) if matched else None)

def replay(d,root,full):
    times=collections.defaultdict(list)
    input_files=load(d/"fixtures.jsonl")
    if full:
        for f in input_files:
            assert sha(root.parent/f["source"].split("/",1)[1])==f["sha256"]
    kernel=collections.Counter()
    for t in load(d/"timings.jsonl"):
        if t["block"]==-1:
            kernel.update(t["kernel_ms"])
        if t["block"]<0:continue
        assert t["plain"] and t["total_ms"]>0
        key=(t["kind"],t["case"],t["input_id"],t["steps"],t["block"],t["variant"])
        times[key].append(t["total_ms"])
    assert all(len(z)==5 for z in times.values())
    factors=collections.defaultdict(lambda:collections.defaultdict(list))
    for key,samples in times.items():
        if key[-1]=="baseline":continue
        ref=times[key[:-1]+("baseline",)]
        factors[key[-1]][key[1]].append(median(ref)/median(samples))
    ratios={}
    for name,items in factors.items():
        assert all(len(t)==2 for t in items.values())
        xs={k:median(t) for k,t in items.items()}
        ratios[name]=dict(median=median(xs.values()),by_input=xs)
    comp=collections.defaultdict(collections.Counter)
    expected=[(t["kind"],t["block"],t["variant"],t["case"]+"."+str(t["repeat"])+".bin")
              for t in load(d/"timings.jsonl") if t["block"]!=-1]
    comparisons=load(d/"comparisons.jsonl")
    actual=[(c["kind"],c["block"],c["variant"],c["file"]) for c in comparisons]
    assert len(expected)==len(set(expected))==len(actual) and set(expected)==set(actual)
    if full:
        assert len(list((d/"raw").rglob("*.bin")))==len(load(d/"timings.jsonl"))
    for c in comparisons:
        k=c["kind"]+("/step1" if c["block"]==-2 else "/full")+"/"+c["variant"]
        q=comp[k]
        q["n"]+=1
        q["ok"]+=int(c["ok"])
        q["exact"]+=int(c["byte_equal"])
        if full:
            base=d/"raw"/c["kind"]/str(c["block"])
            check=compare(base/"baseline"/c["reference"],base/c["variant"]/c["file"],1e-5,1e-5)
            assert all(c[key]==v for key,v in check.items())
        if c["kind"]=="slots":
            assert c["byte_equal"]
        else:
            for field,m in c["metrics"].items():
                q["max_"+field]=max(m["max_abs"],q["max_"+field])
                assert m["nonfinite"]==0 and c["kind_mismatch"]==0
    return dict(ratios=ratios,checks=comp,profile_ms=kernel,inputs=len(input_files))

def main():
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path,help="Directory containing ab_multi, cap_multi, screen1, ...")
    p.add_argument("out",type=Path)
    p.add_argument("--preview",action="store_true",help="Skip byte and geometry rechecks on the small diagnostic export")
    args=p.parse_args()
    result=dict(verified=not args.preview,solver={},replay={})
    project=Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(project))
    for name,n in [("cap_single",1),("cap_multi",8),("ab_multi",48),("ab_solo",6)]:
        folder=args.root/name
        if args.preview and name.startswith("ab"):continue
        rows=load(folder/"results.jsonl")
        assert len(rows)==n and all(r["valid"] for r in rows)
        if not args.preview:
            for row in rows:validate_layout(project/"data/train",folder,row)
        group=result["solver"][name]={}
        for v in sorted({r["variant"] for r in rows}):
            group[v]=events([r for r in rows if r["variant"]==v],folder)
        if name.startswith("ab"):group["pairs"]=paired(rows)
    for name in ["screen1","holdout1","screen2","holdout2"]:
        result["replay"][name]=replay(args.root/name,args.root,not args.preview)
    report=json.loads((args.root/"field.json").read_text())
    assert len(report["cases"])==6 and all(r["validation"]["passed"] for r in report["cases"])
    result["field"]=[dict(data=r["dataset"],mode=r["mode"],max_mm=r["validation"]["max_abs_mm"],
        ratio=r["timing"]["cuda"]["median_us"]/r["timing"]["triton"]["median_us"]) for r in report["cases"]]
    probe=load(args.root/"setup.jsonl")
    assert len(probe)==32
    result["probe"]={str(m):{k:median(x[k] for x in probe if x["repeat"]>0 and x["nodelete"]==m)
       for k in probe[0] if k.endswith("_ms")} for m in [False,True]}
    args.out.write_text(json.dumps(result,indent=2,allow_nan=False),encoding="utf-8")
    print("Checked",list(result["solver"]),"full byte and saved layout checks:",not args.preview)

if __name__=="__main__":
    main()
