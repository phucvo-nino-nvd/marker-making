"""Compare on one physical sheet. No archived score or layout is passed to a solver."""
import os
import sys
from pathlib import Path
from time import monotonic as clock, time
BEGIN = clock()
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
for key in ("OPENBLAS_NUM_THREADS","MKL_NUM_THREADS","NUMEXPR_NUM_THREADS","OMP_NUM_THREADS","RAYON_NUM_THREADS"):
    os.environ[key] = "1"
import csv
import hashlib
import itertools
import math
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import orjson
import numpy as np
import shapely
import checker
from solver import native, rows
from solver.model import Shape

L, W = 6000, 1500
EPS = checker.EPS
SEED = 1

def save(path, obj):
    temp = path.with_suffix(".tmp")
    temp.write_bytes(orjson.dumps(obj))
    temp.replace(path)

def load(path):
    return orjson.loads(path.read_bytes())

def read_input(name):
    d = load(ROOT / "data/train" / name)
    assert (d["L"],d["W"]) == (L,W)
    assert all("vertices" in p for p in d["pieces"])
    return d

def check(data, layout):
    assert data["L"] == L and data["W"] == W
    pieces = {p["id"]:p for p in data["pieces"]}
    counts = {}
    polys = []
    for pl in layout["placements"]:
        i = pl["piece_id"]
        sid = pl["set_id"]
        assert type(sid) is int and sid >= 0
        counts.setdefault(sid,Counter())[i] += 1
        src = np.asarray(pieces[i]["vertices"],float)
        dst = np.asarray(pl["vertices"],float)
        assert src.shape == dst.shape and np.isfinite(dst).all()
        deviation, pts = checker.fit(src,dst)
        assert deviation <= EPS and pts.min() >= -EPS
        assert pts[:,0].max() <= L+EPS and pts[:,1].max() <= W+EPS
        poly = shapely.Polygon(pts)
        assert poly.is_valid
        polys.append(poly)
    need = Counter({i:p["quantity"] for i,p in pieces.items()})
    assert all(c == need for c in counts.values())
    if polys:
        polys = np.asarray(polys,object)
        i,j = shapely.STRtree(polys).query(polys)
        a,b = i[i<j],j[i<j]
        mask = shapely.relate_pattern(polys[a],polys[b],"T********")
        if mask.any():
            # Refit may introduce floating point noise at a shared edge.
            left = shapely.buffer(polys[a[mask]],-EPS/2,join_style="mitre")
            right = shapely.buffer(polys[b[mask]],-EPS/2,join_style="mitre")
            assert not shapely.intersects(left,right).any(), "overlap"
    n=len(counts)
    return {"sets":n,"util_pct":100*n*checker.set_area(data)/(W*L),"pieces":len(polys)}

def combine(pool, upper):
    # The sole size may repeat on a single sheet, with no layer multiplier.
    best = [(0.,())]+[(math.inf,())]*upper
    for n in range(1,upper+1):
        best[n]=min(((best[n-k][0]+v[0],best[n-k][1]+(k,)) for k,v in pool.items() if k<=n),
                    default=(math.inf,()))
    return best

def join(pool, parts):
    offset = 0.
    merged = []
    for k in parts:
        length, poses = pool[k]
        merged.extend((x+offset,y,r) for x,y,r in poses)
        offset += length
    return offset, merged

def solve(name, folder, seconds, threads):
    data=read_input(name)
    upper=math.floor(W*L/checker.set_area(data))
    inp=dict(W=W,order={"M":upper},pieces=[dict(p,size="M") for p in data["pieces"]])
    job=native.Job(inp,"free_180",None,None,None,None)
    shapes=[Shape.read(p) for p in job.pieces]
    cap=min(32,upper,rows.MAX_PIECES//job.pcs)
    rng=random.Random(SEED)
    deadline=BEGIN+seconds-2
    row_end=BEGIN+.55*(seconds-2)
    best=0
    best_length=math.inf
    pool={}
    events=[]
    rejected=0
    lib=rows.library()
    wins=0
    def offer(n,row):
        if row[0] < pool.get(n,(math.inf,None))[0]:
            pool[n]=row
    def checkpoint(stage):
        nonlocal best,best_length,rejected
        dp=combine(pool,upper)
        for n in range(upper,max(0,best-1),-1):
            length,parts=dp[n]
            if length>L+EPS or (n==best and length>=best_length-1e-6):
                continue
            poses=join(pool,parts)[1]
            layout=dict(placements=[dict(set_id=s+1,piece_id=shapes[i].pid,vertices=shapes[i].vertices(p))
                                    for (i,s,_),p in zip(job.items((n,)),poses,strict=True)])
            try:
                score=check(data,layout)
                assert score["sets"]==n
            except AssertionError:
                rejected+=1
                continue
            best=n
            best_length=length
            save(folder/"result.json",layout)
            events.append(dict(stage=stage,seconds=clock()-BEGIN,length=length,parts=parts,**score))
            save(folder/"progress.json",events)
            break
        return dp

    with ThreadPoolExecutor(threads) as executor:
        while clock()<row_end-.4 and best<upper:
            end=min(row_end,clock()+2.)
            work=[executor.submit(rows.make_rows,job,shapes,lib,cap,rng.getrandbits(63),end,lambda:False,True)
                  for _ in range(threads)]
            for f in work:
                for (k,),row in f.result().items():
                    offer(k,row)
            dp=checkpoint("rows")
            if not pool or best==upper:
                break
            # Shorten a full one-more-set target, including combinations longer than the sheet.
            target=best+1
            if dp[target][0]<math.inf:
                offer(target,join(pool,dp[target][1]))
            ranked=sorted(pool,key=lambda k:pool[k][0]/k)
            active=list(dict.fromkeys([target,*dp[target][1],*ranked]))
            active=[k for k in active if k in pool]
            choices=(active+ranked[:max(1,threads//3)]) if len(active)<threads else active
            end=min(row_end,clock()+4.)
            work=[(k,executor.submit(rows.compress,job,shapes,(k,),pool[k],rng.getrandbits(63),end,lambda:False))
                  for k in itertools.islice(itertools.cycle(choices),threads)]
            for k,f in work:
                out=f.result()
                if out[0]<pool[k][0]:
                    wins+=1
                    offer(k,out)
            checkpoint("strip")

    if best<upper and clock()<deadline-1:
        job.max_length=L
        with native.Core(job,threads,SEED) as core:
            counts=list(range(1,min(upper,6)+1))
            mids={k:core.marker((k,)) for k in counts}
            core.ready()
            def collect():
                for k,m in mids.items():
                    coords=core.placements(m)
                    if not coords:
                        continue
                    poses=[]
                    for (i,_,_),pl in zip(job.items((k,)),coords,strict=True):
                        vs=pl["vertices"]
                        r=native.pose(job.pieces[i]["vertices"],vs)[0]
                        poses.append((min(x for x,y in vs),min(y for x,y in vs),r))
                    length=max(x+shapes[i].width for (i,_,_),(x,y,r) in zip(job.items((k,)),poses))
                    offer(k,(length,poses))
                checkpoint("nest")
            if deadline-clock()>1:
                core.nest(list(mids.values()),(deadline-clock())*.25)
                collect()
            while best<upper and deadline-clock()>1:
                target=best+1
                plans=[]
                for k in counts:
                    if k>target:
                        continue
                    q,r=divmod(target,k)
                    plan=[(mids[k],q)]
                    if r:
                        plan.append((mids[r],1))
                    plans.append(plan)
                if target>counts[-1] and target*job.pcs<=rows.MAX_PIECES:
                    if target not in mids:
                        mids[target]=core.marker((target,))
                    plans.append([(mids[target],1)])
                core.race(plans,min(32.,deadline-clock()))
                collect()
    assert best>0, "no valid checkpoint"
    result=check(data,load(folder/"result.json"))
    assert best==result["sets"]
    info=dict(file=name,seed=SEED,upper=upper,seconds=clock()-BEGIN,threads=threads,cores=sorted(os.sched_getaffinity(0)),
              row_improvements=wins,rejected=rejected,stage=events[-1]['stage'],length=best_length,**result)
    save(folder/"score.json",info)
    print(orjson.dumps(info).decode(),flush=True)

if __name__=="__main__":
    assert __debug__, "assertions required for geometry checks"
    solve(sys.argv[1], Path(sys.argv[2]), float(sys.argv[3]), len(os.sched_getaffinity(0)))
