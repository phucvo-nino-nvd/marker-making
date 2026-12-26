"""Check reviewed orders against the cache-free competition checker, then pool by area."""
import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path
from statistics import fmean

import orjson
from phase3a.paired import sha
from phase3a.summarize import load, pool
from phase3b.audit_results import pooled_hit, require, close
from phase3b.review import check_case, use_reference, REFERENCE


def inspect(task, *, hybrid=False):
    folder, job, budget = task
    s, n, tag = job["seed"], job["order"], job["variant"]
    path = folder/str(s)/tag/n
    tr = load(path/"trace.json")
    r = check_case((folder,s,n,tag,budget,job["exit_s"]), hybrid=hybrid)
    c = r["check"]
    order = Path("data/orders")/(n+".json")
    width = load(order)["W"]
    snap = path/f"{budget}.json"
    stats = tr["stats"]
    require(c["valid"] and c["choices"]==c["verified"]==3
            and c["sha256"]==sha(snap) and c["input_sha256"]==tr["input_sha256"]==sha(order), path)
    require(tr["variant"]==tag and tr["order"]==n and tr["seed"]==s
            and tr.get("search4")== (None if tag=="overlap" else tag),path)
    require(all(tr[key] is True for key in ("profile_pair","profile_check","profile_duet","profile_overlap"))
            and tr["profile_schedule"] is False and tr["rotation"]=="free"
            and (hybrid or (tr["device"]=="cpu" and not stats.get("gpu_layouts") and not job["gpu"]))
            and stats["native_calls"]>0
            and tr["cpu"]==sorted(map(int,job["cores"].split(","))),path)
    require(0<=tr["startup_s"]<=job["first3"]==tr["first3_wall_s"]<=c["ready_s"]<=budget
            and tr["last_write_s"]==job["last"]<=job["exit_s"]<math.inf
            and tr["solver_start_s"]==0 and close(tr["solver_deadline_s"],budget-stats["wall_reserve_s"])
            and close(c["utilization_pct"],job["u"]),path)
    before,count,prev=tr["startup_s"],0,0
    for event in tr["events"]:
        require(before<=event["s"]<=job["last"] and count<=event["n"]<=3
                and event["u"]>=prev-1e-8 and close(event["area_mm2"],c["area_mm2"])
                and close(event["fabric_mm2"],width*event["length_mm"])
                and close(event["u"],100*event["area_mm2"]/event["fabric_mm2"]),path)
        before,count,prev=event["s"],event["n"],event["u"]
    end=r["events"][-1]
    require(end["s"]==c["ready_s"] and r["events"][0]["s"]==job["first3"]
            and close(end["length_mm"],c["length_mm"]) and close(end["u"],c["utilization_pct"]),path)
    obj=orjson.loads(snap.read_bytes())
    markers=obj["candidates"][obj["best"]]["score"]["markers"]
    key=max(markers,key=lambda m:m["layers"]*m["length_mm"])
    require(close(math.fsum(m["layers"]*m["length_mm"] for m in markers),c["length_mm"]),path)
    row = dict(seed=s,order=n,arm=tag,u=c["utilization_pct"],length_m=c["length_mm"]/1000,
               area_mm2=c["area_mm2"],fabric_mm2=c["fabric_mm2"],width=width,
               delta90_m2=(c["fabric_mm2"]-c["area_mm2"]/.90)/1e6,
               dominant="-".join(str(key["mix"][a]) for a in ("S","M","L","XL")),
               layers=key["layers"],share=key["length_mm"]*key["layers"]/c["length_mm"],
               dominant_u=key["utilization_pct"],markers=len(markers),verified=c["verified"],
               ready=c["ready_s"],last=job["last"],exit=job["exit_s"],on_time=job["exit_s"]<=budget,
               sha256=c["sha256"],rss_mib=r["rss_mib"],checks=r["metrics"]["checks"],
               check_s=r["metrics"]["check_s"],duet_s=r["metrics"]["duet_s"],
               layouts=stats.get("layouts",0),improved=stats.get("improved",0),
               **{k:v for k,v in stats.items() if k.startswith(("joint_","alns_","compact4_","duo_","extra_"))})
    return row,r["events"]


def group(rows):
    score=pool([dict(x,length_mm=x["length_m"]*1000) for x in rows])
    score.update(delta90_m2=math.fsum(x["delta90_m2"] for x in rows),
                 verified=sum(x["verified"] for x in rows),on_time=sum(x["on_time"] for x in rows),
                 latest_exit=max(x["exit"] for x in rows),latest_write=max(x["last"] for x in rows))
    return score


def collect_counts(cohort):
    counters = Counter()
    for row in cohort:
        for key, value in row.items():
            if key.startswith(("alns_", "compact4_", "joint_", "duo_", "extra_")):
                if key.endswith("_max_s"):
                    counters[key] = max(counters[key], value)
                else:
                    counters[key] += value
    return counters


def review(root, jobs=4):
    meta=load(root/"manifest.json")
    load(root/"done.json")
    for f,d in meta["sha256"].items():
        require(sha(Path(f))==d,f)
    names,seeds,tags,limit=map(meta.get,("orders","seeds","variants","seconds"))
    expected=set(product(seeds,names,tags))
    lines=[json.loads(l) for l in (root/"times.jsonl").read_text().splitlines()]
    require(len(lines)==len(expected)==len(seeds)*len(names)*len(tags)
            and {(j["seed"],j["order"],j["variant"]) for j in lines}==expected
            and tags[0]=="overlap",root)
    waves,used={},defaultdict(set)
    for j in lines:
        w=j["wave"]
        cores=set(map(int,j["cores"].split(",")))
        phys={meta["topology"][str(c)] for c in cores}
        require(waves.setdefault((j["seed"],j["order"]),w)==w and len(cores)==len(phys)==2
                and cores<=set(meta["cores"]) and not phys.intersection(used[w]),j)
        used[w].update(phys)
    reference=Path("original/checker.py")
    require(sha(reference)==REFERENCE,"original checker")
    with ProcessPoolExecutor(jobs,initializer=use_reference,initargs=(reference,)) as workers:
        cases=list(workers.map(inspect,[(root,j,limit) for j in lines]))
    rows=[c[0] for c in cases]
    streams={(r["seed"],r["arm"],r["order"]):ev for r,ev in cases}
    with (root/"cases.csv").open("w",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=dict.fromkeys(k for row in rows for k in row),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    all_groups={}
    for tag in tags:
        res={}
        cohort=[x for x in rows if x["arm"]==tag]
        counters=collect_counts(cohort)
        for s in seeds:
            side=[x for x in cohort if x["seed"]==s]
            base={r["order"]:r for r in rows if r["seed"]==s and r["arm"]==tags[0]}
            goal=group(list(base.values()))
            point=group(side)
            deltas=[x["u"]-base[x["order"]]["u"] for x in side]
            point.update(delta_pp=point["u"]-goal["u"],saved_m=goal["length_m"]-point["length_m"],
                         wins=sum(d>1e-7 for d in deltas),losses=sum(d< -1e-7 for d in deltas),
                         hit_s=pooled_hit({n:streams[s,tag,n] for n in names},goal["u"]),
                         omit={n:group([x for x in side if x["order"]!=n])["u"]-
                                group([base[k] for k in names if k!=n])["u"] for n in names if len(names)>1})
            res[s]=point
        mean={k:fmean(p[k] for p in res.values()) for k in ("u","delta_pp","saved_m","length_m","delta90_m2")}
        all_groups[tag]=dict(by_seed=res,mean=mean,counts=counters,**{k:sum(r[k] for r in res.values())
                             for k in ("verified","on_time","wins","losses")},
                             latest_exit=max(r["exit"] for r in cohort),latest_write=max(r["last"] for r in cohort))
        print(tag,round(mean["u"],6),round(mean["delta_pp"],6),
              all_groups[tag]["on_time"],"/",len(cohort),round(all_groups[tag]["latest_exit"],3))
    out=dict(verified=3*len(cases),budget=limit,orders=names,seeds=seeds,reference=REFERENCE,arms=all_groups)
    (root/"audit.json").write_text(json.dumps(out,indent=2,allow_nan=False)+"\n")


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root",type=Path)
    cli.add_argument("--jobs",type=int,default=4)
    args=cli.parse_args()
    review(args.root,args.jobs)
