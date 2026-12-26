"""Combine a development sweep and a held-out sweep without pooling seed winners."""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import fmean, median

from phase3a.summarize import load, pool
from phase3b.audit_results import close, require
from phase3b.review import REFERENCE


def experiment(root, tag):
    meta = load(root/"manifest.json")
    audit = load(root/"audit.json")
    diag = load(root/"diagnostics.json")
    names = set(meta["orders"])
    require(audit["reference"]==REFERENCE and audit["seeds"]==meta["seeds"]
            and audit["orders"]==meta["orders"] and meta["variants"][0]=="overlap"
            and tag in meta["variants"][1:] and audit["budget"]==meta["seconds"],root)
    with (root/"cases.csv").open() as f:
        rows = list(csv.DictReader(f))
    by_seed = {}
    for seed in meta["seeds"]:
        info = {}
        curves = diag["curves"][str(seed)]
        for arm in ("overlap",tag):
            raw = [r for r in rows if r["arm"]==arm and int(r["seed"])==seed]
            require(len(raw)==len(names) and {r["order"] for r in raw}==names,root)
            data = {r["order"]: {k:float(r[k]) for k in (
                "area_mm2","fabric_mm2","width","u","length_m","ready","last","exit","verified",
                "rss_mib","check_s","duet_s","layouts","improved")} for r in raw}
            for n,p in data.items():
                require(p["verified"]==3 and 0<p["ready"]<=meta["seconds"] and
                        p["ready"]<=p["last"]<=p["exit"] and
                        close(p["fabric_mm2"],p["width"]*1000*p["length_m"]) and
                        close(p["u"],100*p["area_mm2"]/p["fabric_mm2"]),n)
                p["length_mm"]=1000*p["length_m"]
            reviewed = audit["arms"][arm]["by_seed"][str(seed)]
            require(close(pool(data.values())["u"],reviewed["u"]),root)
            info[arm]=dict(rows=data,point=reviewed,curve=curves["modes"][arm])
        for n in names:
            for k in ("area_mm2","width"):
                require(close(info[tag]["rows"][n][k],info["overlap"]["rows"][n][k]),n)
        require(close(info[tag]["point"]["u"]-info["overlap"]["point"]["u"],
                      info[tag]["point"]["delta_pp"]),seed)
        by_seed[seed]=info
    return meta,by_seed


def summarize(records, tag, budget):
    seeds = list(records)
    base = "overlap"
    names = sorted(records[seeds[0]][base]["rows"])
    arms = {}
    for arm in (base,tag):
        rows = [x for pair in records.values() for x in pair[arm]["rows"].values()]
        pts = [pair[arm]["point"] for pair in records.values()]
        curves = [pair[arm]["curve"] for pair in records.values()]
        res = {k:fmean(p[k] for p in pts) for k in ("u","length_m","delta_pp","saved_m","delta90_m2")}
        res.update(cases=len(rows),valid=int(sum(r["verified"] for r in rows)),
                   exited=sum(x["exit"]<=budget for x in rows),written=sum(x["last"]<=budget for x in rows),
                   last_exit=max(x["exit"] for x in rows),last_write=max(x["last"] for x in rows),
                   peak_mib=max(x["rss_mib"] for x in rows),median_exit=median(x["exit"] for x in rows),
                   mean_check_s=fmean(x["check_s"] for x in rows),
                   mean_duet_s=fmean(x["duet_s"] for x in rows),
                   mean_layouts=fmean(x["layouts"] for x in rows),
                   mean_improved=fmean(x["improved"] for x in rows),
                   mean_common_pp=fmean(c["common_pp"] for c in curves),
                   u_at={t:fmean(c["u_at"][t] for c in curves)
                         for t in sorted(set.intersection(*(set(c["u_at"]) for c in curves)),key=float)})
        arms[arm]=res
    breakdown = {}
    for n in names:
        bs = [pair[base]["rows"][n] for pair in records.values()]
        ts = [pair[tag]["rows"][n] for pair in records.values()]
        gains = [b["fabric_mm2"]-t["fabric_mm2"] for b,t in zip(bs,ts)]
        d = [t["u"]-b["u"] for b,t in zip(bs,ts)]
        omit = []
        for s,pair in records.items():
            def rest(arm):
                return pool([p for name,p in pair[arm]["rows"].items() if name!=n])["u"]
            delta = rest(tag)-rest(base)
            require(close(pair[tag]["point"]["omit"][n],delta),n)
            omit.append(delta)
        breakdown[n] = dict(base=fmean(b["u"] for b in bs),trial=fmean(t["u"] for t in ts),
                            delta_pp=fmean(d),saved_m2=fmean(gains)/1e6,
                            gap_m2=fmean(t["fabric_mm2"]-t["area_mm2"]/.90 for t in ts)/1e6,
                            wins=sum(x>1e-7 for x in d),losses=sum(x< -1e-7 for x in d),
                            omit_pp=fmean(omit),deltas=d)
    totals = {k:sum(r[k] for r in breakdown.values()) for k in ("wins","losses","saved_m2")}
    require(close(totals["saved_m2"],arms[base]["delta90_m2"]-arms[tag]["delta90_m2"]),"area")
    return dict(seeds=seeds,arms=arms,**totals,omit_min_pp=min(r["omit_pp"] for r in breakdown.values()),
                omit_max_pp=max(r["omit_pp"] for r in breakdown.values()),by_order=breakdown,
                paired={s:{k:pair[tag]["point"][k] for k in ("delta_pp","saved_m","hit_s","wins","losses")}
                        for s,pair in records.items()})


def confirm(first, second, tag):
    dev, a = experiment(first,tag)
    test, b = experiment(second,tag)
    for k in ("sha256","python","kernel","seconds","orders"):
        require(dev[k]==test[k],k)
    require(not a.keys() & b.keys() and len(dev["orders"])>1 and
            set(dev["cores"])==set(test["cores"]) and dev["topology"]==test["topology"],"pairing")
    groups = {"development":a,"held_out":b,"combined":{**a,**b}}
    return {k:summarize(g,tag,dev["seconds"]) for k,g in groups.items()}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("development",type=Path)
    cli.add_argument("held_out",type=Path)
    cli.add_argument("arm")
    args=cli.parse_args()
    print(json.dumps(confirm(args.development,args.held_out,args.arm),indent=2,allow_nan=False))
