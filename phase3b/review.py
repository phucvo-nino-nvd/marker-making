"""Verify each cold-start snapshot once, then compare to the specified control."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from hashlib import sha256
import json
from importlib.util import module_from_spec,spec_from_file_location
import sys
from pathlib import Path
from statistics import fmean, median

from phase3a.summarize import load, inspect, compare, p95
from phase3b.audit_results import audit


REFERENCE="4936098440b0db58e2709e4e35c765210c68bd7df220e9548dd711a485b93a36"


def use_reference(path):
    # Pin the external scoring code, independently of the implementation
    # under test. Each verifier process instantiates it with cache=False.
    from order_profile import verify
    if sha256(path.read_bytes()).hexdigest()!=REFERENCE:
        raise ValueError("Expected unmodified LF checker.py from 7619e3c")
    spec=spec_from_file_location("phase3b_reference",path)
    module=module_from_spec(spec)
    sys.modules[spec.name]=module
    spec.loader.exec_module(module)
    verify.checker=module


def check_case(args, *, hybrid=False):
    row=inspect(args, hybrid=hybrid)
    folder,s,n,arm,_,_=args
    tr=load(folder/str(s)/arm/n/"trace.json")
    stats=tr["stats"]
    metrics=row["metrics"]
    keys=("check_prefilter_skips","check_cache_hits","check_cache_misses","check_cache_evictions",
          "check_cache_oversize","plan_refresh_clipped","plan_final_clipped","duet_reaped",
          "duet_reap_pending","duet_clipped","duet_fallback","duet_lines","duet_dominated",
          "duet_killed","duet_timeout","duet_failure","duet_read_s","duet_parse_s",
          "duet_refresh_s","duet_shutdown_s","duet_accept_clipped","duet_refresh_clipped")
    metrics.update({k:stats.get(k,0) for k in keys})
    metrics.update({k:v for k,v in stats.items() if k.startswith(("sched_", "overlap_"))
                    and k not in metrics})
    for op,name in [("Planner.refresh","refresh"),("Planner.emit","emit"),
                    ("Duet.accept.strip","strip_accept"),("Duet.accept.native","duet_native"),
                    ("Session.accept","accept"),("publish","publish"),("Checker._positions","positions")]:
        stat=tr["timing"]["main"].get(op,{})
        metrics[name+"_s"]=stat.get("inclusive_s",0)
        metrics[name+"_calls"]=stat.get("count",0)
    row["rss_mib"]=tr["max_rss_kib"]/1024
    row["deadline"]=tr["solver_deadline_s"]
    return row


def dist(numbers):
    return dict(median=median(numbers),p95=p95(numbers),maximum=max(numbers))


def summarize(cases,budget):
    out={}
    for arm in sorted({r["tag"] for r in cases}):
        group=[r for r in cases if r["tag"]==arm]
        keys=sorted({k for r in group for k in r["metrics"] if "_max" not in k})
        totals={k:sum(r["metrics"].get(k,0) for r in group) for k in keys}
        times={k:dist([r[k] for r in group]) for k in ("first3","startup","last_write","exit","rss_mib")}
        hit_rate=totals["check_cache_hits"]/max(1,totals["check_cache_hits"]+totals["check_cache_misses"])
        out[arm]=dict(total=totals,**times,cache_hit_rate=hit_rate,
                      n=len(group),in_time=sum(r["exit"]<=budget for r in group),
                      written=sum(r["last_write"]<=budget for r in group),
                      worst=sorted([dict(order=r["name"],seed=r["seed"],exit=r["exit"])
                                    for r in group],key=lambda r:-r["exit"])[:3])
    return out


def save(p,data):
    p.write_text(json.dumps(data,indent=2,allow_nan=False)+"\n")


def review(root,jobs,checker):
    meta=load(root/"manifest.json")
    elapsed=load(root/"done.json")
    budget,arms,names,seeds=map(meta.get,("seconds","variants","orders","seeds"))
    times=[json.loads(t) for t in (root/"times.jsonl").read_text().splitlines()]
    if len(times)!=len(seeds)*len(names)*len(arms):
        raise ValueError("Incomplete matrix")
    for f,expected in meta["sha256"].items():
        if sha256(Path(f).read_bytes()).hexdigest()!=expected:
            raise ValueError("Changed source or binary: "+f)
    tasks=[(root,r["seed"],r["order"],r["variant"],budget,r["exit_s"]) for r in times]
    if sha256(checker.read_bytes()).hexdigest()!=REFERENCE:
        raise ValueError("Wrong reference checker")
    with ProcessPoolExecutor(jobs,initializer=use_reference,initargs=(checker,)) as pool:
        cases=list(pool.map(check_case,tasks))
    stats=summarize(cases,budget)
    table=[]
    for r in cases:
        table.append(dict(seed=r["seed"],order=r["name"],variant=r["tag"],
                          u=r["check"]["utilization_pct"],length_m=r["check"]["length_mm"]/1000,
                          verified=r["check"]["verified"],ready_s=r["check"]["ready_s"],
                          first3_s=r["first3"],last_write_s=r["last_write"],exit_s=r["exit"],
                          exit_in_time=r["exit"]<=budget,rss_mib=r["rss_mib"],**r["metrics"]))
    with (root/"cases.csv").open("w",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=dict.fromkeys(k for row in table for k in row))
        writer.writeheader()
        writer.writerows(table)
    comparisons=[]
    summary={}
    for arm in arms[1:]:
        tags=[arms[0],arm]
        results={}
        sub=[n for n in names if n!="dev3-105-pcs"]
        for s in seeds:
            rows={(r["tag"],r["name"]):r for r in cases if r["seed"]==s and r["tag"] in tags}
            results[str(s)]=dict(all=compare(rows,tags,names,budget),
                                 main=compare(rows,tags,sub,budget) if sub else None)
        points=[g["all"]["marks"][str(budget)] for g in results.values()]
        remaining=[g["main"]["marks"][str(budget)] for g in results.values() if g["main"]]
        scores=dict(mean_base=fmean(e[arms[0]]["u"] for e in points),
                    mean_trial=fmean(e[arm]["u"] for e in points),
                    mean_delta_pp=fmean(e["delta_pp"] for e in points),
                    mean_saved_m=fmean(e["saved_m"] for e in points),
                    no_dev3_pp=fmean(e["delta_pp"] for e in remaining) if remaining else None,
                    wins=sum(e["wins"] for e in points),losses=sum(e["losses"] for e in points))
        summary[arm]=scores
        out=root/("vs_"+arm)
        out.mkdir(exist_ok=True)
        subset=[{k:v for k,v in r.items() if k!="events"} for r in cases if r["tag"] in tags]
        save(out/"summary.json",dict(variants=tags,orders=names,budget=budget,results=results,
             verified=sum(r["check"]["verified"] for r in subset),cases=subset,**scores))
        comparisons.append(out)
    verified=audit(root,comparisons)
    verified.update(**elapsed,stats=stats,overall=summary,reference_sha256=REFERENCE)
    save(root/"audit.json",verified)
    print(root,"audited",verified["verified_candidates"])
    for tag in arms:
        s=stats[tag]
        print(tag,s["in_time"],s["n"],round(s["exit"]["maximum"],3),
              round(s["total"]["check_s"],3),round(summary.get(tag,{}).get("mean_delta_pp",0),5))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root",type=Path)
    cli.add_argument("--jobs",type=int,default=4)
    cli.add_argument("--checker",type=Path,default=Path("original/checker.py"))
    args=cli.parse_args()
    review(args.root,args.jobs,args.checker)
