from pathlib import Path
import os,sys,subprocess,hashlib,json,csv,time,math,warnings
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from time import monotonic as clock
import argparse,gzip
root = Path(__file__).resolve().parent
home = root / 'runs' / 'orders-gap0-90s'
source_commit = '7a55fff714988fb0afad5b9d04779296296b664e'
for k in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS','RAYON_NUM_THREADS','NUMEXPR_NUM_THREADS'):
    os.environ[k]='1'
os.environ['CUDA_VISIBLE_DEVICES']=''
from final_checker import Checker, SIZES, aggregate
import orjson
import numpy as np
from scipy.optimize import milp,LinearConstraint
warnings.filterwarnings('ignore',message='Unrecognized options detected.*')
binary=Path(os.environ.get('IU_NEST_BIN') or root/'solver/target/release/nest')
def now():
    return datetime.now(timezone.utc).isoformat()
def save(path,data):
    tmp=path.with_suffix('.part')
    tmp.write_bytes(orjson.dumps(data,option=orjson.OPT_INDENT_2))
    tmp.replace(path)
def read(path): return orjson.loads(path.read_bytes())
def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def select():
    groups = {}
    for cpu in sorted(os.sched_getaffinity(0)):
        topology = Path(f'/sys/devices/system/cpu/cpu{cpu}/topology')
        physical = (topology/'thread_siblings_list').read_text().strip()
        groups.setdefault(physical,cpu)
    if len(groups)<16:
        raise SystemExit("The order benchmark needs 16 physical cores.")
    return list(groups.values())[:16]

def solve(path,cpus):
    start=clock()
    folder=home/path.stem
    folder.mkdir(exist_ok=True)
    data=read(path)
    fast_check=os.environ.get('IU_FAST_CHECK')=='1'
    if fast_check:
        from fast_checker import FastChecker
        chk=FastChecker(data)
    else:
        chk=Checker(data)
    demand=tuple(chk.order[s] for s in SIZES)
    active=[s for s in SIZES if chk.order[s]]
    jobs=[({s:1},n) for n in (1,4,7) for s in active]
    if len(active)==4:
        jobs.extend([({'S':1,'M':1},3),({'L':1,'XL':1},3),({'S':1,'XL':1},4),({'M':1,'L':1},4)])
    else:
        jobs=[({active[i%len(active)]:1},n) for i,n in enumerate([1,2,3,4,5,6,7,8,9,10,12,14,15,18,20,21])]
    assert len(jobs)==16
    def lane(i):
        mix,target=jobs[i]
        piece_map={str(j):p for j,p in enumerate(data['pieces']) if p['size'] in mix}
        problem=dict(W=data['W'],pieces=[dict(p,id=j) for j,p in piece_map.items()])
        ideal=sum(chk.unit[s] for s in mix)/data['W']
        work=folder/f'lane{i:02d}'
        work.mkdir(exist_ok=True)
        best={}
        ub=.985
        lb=.4
        goal=.55 if target==1 else (.805 if target<=4 else .835)
        trial=0
        with (work/'log.txt').open('w') as log:
            while clock()<start+84:
                trial+=1
                problem['L']=target*ideal/goal
                inp=work/f'{trial}.json'
                out=work/f'{trial}.out'
                save(inp,problem)
                sec=min((6 if target==1 else 13) if trial<=2 else (14 if target==1 else 23),start+87-clock())
                if sec<2:break
                args=['taskset','-c',str(cpus[i]),str(binary),str(inp),str(out),'--threads','1','--seed','223','--blocks','1','--rot-step','180','--time-limit',str(sec)]
                print('trial',trial,mix,target,goal,sec,file=log,flush=True)
                try:
                    rc=subprocess.run(args,timeout=min(sec+.4,start+87.8-clock()),stdout=log,stderr=subprocess.STDOUT).returncode
                except subprocess.TimeoutExpired: rc=124
                n=0
                if out.exists():
                    original=read(out)['placements']
                    ids={}
                    places=[]
                    for r in original:
                        p=piece_map[str(r['piece_id'])]
                        sid=ids.setdefault((r['set_id'],p['size']),len(ids)+1)
                        places.append(dict(marker_id=1,piece_id=p['id'],size=p['size'],set_id=sid,vertices=r['vertices']))
                    if places:
                        counts=Counter(s for _,s in ids)
                        score=chk.check(dict(markers=[dict(marker_id=1,spreads=[1])],placements=places),mix=dict(counts))
                        if score['valid']:
                            n=counts[next(iter(mix))]
                            key=tuple(counts[s] for s in SIZES)
                            if score['length_mm']<best.get(key,(math.inf,))[0]:
                                best[key]=(score['length_mm'],places,str(out.relative_to(home)))
                        else:
                            print('invalid',score['errors'],file=log,flush=True)
                print('status',rc,n,file=log,flush=True)
                if n>=target:
                    lb=max(lb,goal,min(.974,n*ideal/score['length_mm']))
                    ub=max(ub,lb+.004)
                else: ub=min(ub,goal)
                if ub-lb<.004:
                    ub=min(.99,lb+.012)
                goal=min(.986,lb+min(.055,.5*(ub-lb))) if n>=target or lb>.4 else max(.34,goal-.06)
        return best
    pool={}
    with ThreadPoolExecutor(max_workers=16) as executor:
        for group in executor.map(lane,range(16)):
            for k,v in group.items():
                if k not in pool or v[0]<pool[k][0]:pool[k]=v
    counts=np.array(list(pool)).T
    c=np.array([p[0] for p in pool.values()])
    solution=milp(c=c,integrality=1,constraints=LinearConstraint(counts,demand,demand),options={'time_limit':.6,'threads':1,'mip_rel_gap':0.0})
    assert solution.x is not None,(path,list(pool),solution.message)
    layers=np.rint(solution.x).astype(int)
    assert np.array_equal(counts@layers,demand)
    markers=[]; placements=[]; sources=[]
    for (k,(length,rows,origin)),h in zip(pool.items(),layers):
        if h==0:continue
        mid=len(markers)+1
        markers.append(dict(marker_id=mid,spreads=[int(h)]))
        placements.extend(dict(r,marker_id=mid) for r in rows)
        sources.append(dict(marker_id=mid,source=origin,mix=k,layers=int(h),length=length))
    result=dict(markers=markers,placements=placements)
    # Never promote cached candidate geometry to a final result in fast mode.
    total=(Checker(data,cache=False) if fast_check else chk).check(result)
    if not total['valid']:
        raise AssertionError(total['errors'])
    save(folder/'result.json',result)
    desc=dict(file=path.name,candidates=len(pool),inputs=digest(path),sources=sources,seconds=clock()-start)
    assert desc['seconds']<=90
    save(folder/'record.json',desc)
    return desc
def audit():
    scores=[]; records=[]
    for path in sorted((root/'data/orders').glob('*.json')):
        folder=home/path.stem
        if not (folder/'record.json').exists():continue
        desc=read(folder/'record.json')
        assert desc['inputs']==digest(path) and desc['seconds']<=90
        score=Checker(read(path)).check(read(folder/'result.json'),elapsed_s=desc['seconds'])
        assert score['valid'],score
        scores.append(score)
        records.append(dict(file=path.name,seconds=desc['seconds'],**{k:score[k] for k in ['valid','utilization_pct','products','marker_count','length_mm','area_mm2','fabric_mm2']}))
    with (home/'verified.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(records[0]))
        w.writeheader();w.writerows(records)
    report=aggregate(scores)
    report.update(max_seconds=max(v['seconds'] for v in records),products=sum(v['products'] for v in records))
    save(home/'verified.json',report)
    return report

def verify_archive(folder):
    scores = []
    for path in sorted((root/'data/orders').glob('*.json')):
        archive = folder / (path.stem + '.json.gz')
        entry = orjson.loads(gzip.decompress(archive.read_bytes()))
        assert entry['input_sha256'] == digest(path)
        assert 0 < entry['seconds'] <= 90
        score = Checker(read(path)).check(entry['result'],elapsed_s=entry['seconds'])
        assert score['valid'], (path.name, score['errors'])
        scores.append(score)
    summary = aggregate(scores)
    assert summary['valid_count'] == 11
    expected = read(folder/'verified.json')
    for key in ('length_mm','fabric_mm2','area_mm2','utilization_pct'):
        assert math.isclose(summary[key],expected[key],rel_tol=1e-10)
    print(summary)

if __name__=='__main__':
    parser = argparse.ArgumentParser(description="Run the 11 orders on 16 physical CPU cores.")
    parser.add_argument('--output',type=Path,default=home)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--verify-archive',action='store_true')
    mode.add_argument('--audit',action='store_true',help='Check an existing run in --output')
    args = parser.parse_args()
    home = args.output.resolve()
    if args.verify_archive:
        for archive in ('orders-gap0', 'orders'):
            print(archive)
            verify_archive(root / 'docs' / archive)
        sys.exit()
    if args.audit:
        if not list(home.glob('*/record.json')):
            parser.error('No results found in the output directory')
        print(audit())
        sys.exit()
    if not binary.is_absolute():
        parser.error('IU_NEST_BIN must be an absolute path')
    if not binary.is_file():
        if os.environ.get('IU_NEST_BIN'):
            parser.error(f'IU_NEST_BIN does not point to a file: {binary}')
        parser.error('Build solver/target/release/nest first')
    if home.exists() and any(home.iterdir()):
        parser.error('Use a new output directory for each run')
    from perf.gap import require_gap
    require_gap(binary, 0)
    cpus=select()
    os.sched_setaffinity(0,set(cpus))
    home.mkdir(parents=True,exist_ok=True)
    config=dict(started=now(),cpus=cpus,seed=223,budget=90,base_commit=source_commit,
                gap_mm=0,search_margin_mm=0.03,avx_requested=os.environ.get('IU_C_RUST')=='1',
                binary=digest(binary),runner=digest(Path(__file__)),checker=digest(root/'final_checker.py'))
    if os.environ.get('IU_FAST_CHECK')=='1':
        config['candidate_checker']=digest(root/'fast_checker.py')
    save(home/'config.json',config)
    for path in sorted((root/'data/orders').glob('*.json')):
        print(now(),path.name,flush=True)
        solve(path,cpus)
        print(now(),audit(),flush=True)
    assert audit()['valid_count']==11
