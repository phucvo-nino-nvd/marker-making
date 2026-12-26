import csv
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import statistics
import fcntl
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty, Queue
from threading import Lock
from datetime import datetime,timezone

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
SELECTED=list(csv.DictReader((HERE/'resonance.csv').open()))
BUDGET=290
CHANNELS=3
THREADS=16

def now():
    return datetime.now(timezone.utc).isoformat()

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def dump(path,o):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(o,indent=2)+'\n')
    tmp.replace(path)

def summarize(audit=False):
    if audit:
        from fixed_sheet import check,load,read_input
    result=[]
    for row in SELECTED:
        path=HERE/Path(row['file']).stem
        score=path/'score.json'
        if not score.exists():
            continue
        info=json.loads(score.read_text())
        assert info['file']==row['file'] and info['seed']==1
        n=info['sets']
        pct=info['util_pct']
        if audit:
            data=read_input(info['file'])
            assert digest(ROOT/'data/train'/info['file'])==row['input_sha256']
            validated=check(data,load(path/'result.json'))
            assert validated['sets']==n and abs(validated['util_pct']-pct)<1e-9
        result.append(dict(file=info['file'],resonance_pct=float(row['resonance_pct']),b911_pct=pct,
            delta_pp=pct-float(row['resonance_pct']),resonance_sets=int(row['resonance_sets']),b911_sets=n,
            delta_sets=n-int(row['resonance_sets']),seconds=round(info['seconds'],3),stage=info['stage'],
            layout_sha256=digest(path/'result.json')))
    if not result:
        return
    name='verified' if audit else 'comparison'
    with (HERE/(name+'.tmp')).open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(result[0]),lineterminator='\n')
        w.writeheader()
        w.writerows(result)
    (HERE/(name+'.tmp')).replace(HERE/(name+'.csv'))
    out=dict(completed=len(result),resonance_pct=statistics.mean(r['resonance_pct'] for r in result),
        b911_pct=statistics.mean(r['b911_pct'] for r in result),
        delta_pp=statistics.mean(r['delta_pp'] for r in result),
        wins=sum(r['delta_sets']>0 for r in result),ties=sum(r['delta_sets']==0 for r in result),
        losses=sum(r['delta_sets']<0 for r in result),
        resonance_sets=sum(r['resonance_sets'] for r in result),b911_sets=sum(r['b911_sets'] for r in result),
        mean_seconds=statistics.mean(r['seconds'] for r in result),max_seconds=max(r['seconds'] for r in result),
        checked=audit,updated=now())
    dump(HERE/(name+'.json'),out)
    return out

def select_cpus():
    def cpu():
        return [list(map(int,l.split()[1:9])) for l in open('/proc/stat') if l.startswith('cpu') and l[3].isdigit()]
    a=cpu()
    time.sleep(2)
    b=cpu()
    def load(i):
        return 1-(b[i][3]-a[i][3])/max(1,sum(b[i])-sum(a[i]))
    pairs={tuple(map(int,p.read_text().strip().split(','))) for p in Path('/sys/devices/system/cpu').glob('cpu[0-9]*/topology/thread_siblings_list')}
    available=os.sched_getaffinity(0)
    pairs=[p for p in sorted(pairs) if set(p)&available]
    active=sorted(pairs,key=lambda p:sum(map(load,p)))[:THREADS*CHANNELS]
    assert len(active)==THREADS*CHANNELS
    cpus=[min(set(pair)&available,key=load) for pair in active]
    return [cpus[k::CHANNELS] for k in range(CHANNELS)]

def run():
    lock=(HERE/'run.lock').open('a')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    assert len(SELECTED)==len({r['file'] for r in SELECTED})==50
    todo=Queue()
    for row in SELECTED:
        assert digest(ROOT/'data/train'/row['file'])==row['input_sha256']
        if not (HERE/Path(row['file']).stem/'score.json').exists():
            todo.put(row['file'])
    groups=select_cpus()
    start=time.monotonic()
    config=dict(started=now(),groups=groups,seed=1,budget=BUDGET,width=1500,length=6000,gap=0,
                archived_gap=1,planned=todo.qsize(),hashes={str(p.relative_to(ROOT)):digest(p) for p in
                [HERE/'fixed_sheet.py',HERE/'compare.py',HERE/'resonance.csv',ROOT/'checker.py',
                *sorted((ROOT/'solver').glob('*.py')),*(ROOT/'solver/target/release'/n for n in ['strip','marker-nest','librows.so'])]})
    dump(HERE/'config.json',config)
    mutex=Lock()
    def worker(cpus):
        while True:
            try:
                name=todo.get_nowait()
            except Empty:
                return
            directory=HERE/Path(name).stem
            directory.mkdir(exist_ok=True)
            print(now(),'start',name,cpus,flush=True)
            args=['taskset','-c',','.join(map(str,cpus)),sys.executable,'-B',str(HERE/'fixed_sheet.py'),name,str(directory),str(BUDGET)]
            with (directory/'worker.log').open('w') as output:
                proc=subprocess.Popen(args,cwd=ROOT,stdout=output,stderr=subprocess.STDOUT,start_new_session=True)
                try:
                    code=proc.wait(timeout=300)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid,signal.SIGKILL)
                    proc.wait()
                    code=124
            with mutex:
                summary=summarize()
                print(now(),'exit',code,name,summary,flush=True)
                if code:
                    print((directory/'worker.log').read_text()[-700:],flush=True)
    with ThreadPoolExecutor(CHANNELS) as pool:
        list(pool.map(worker,groups))
    config.update(finished=now(),elapsed_s=time.monotonic()-start)
    dump(HERE/'config.json',config)
    summary=summarize(audit=True)
    print(now(),summary,flush=True)
    assert summary and summary['completed']==50

if __name__=='__main__':
    if '--audit' in sys.argv:
        print(summarize(audit=True))
    else:
        run()
