"""Run final orders by default, 'train' for sheets, or 'native' for CPU parity."""
import argparse
import csv
import glob
import gzip
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
import warnings
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from queue import Queue
from time import monotonic as clock


def _sheet_args(argv):
    # Retain historical "bench.py 1000 2 ..." invocations as well as explicit train.
    return bool(argv) and (argv[0] == "train" or argv[0].isdigit())


# Only the 16-lane order process needs single-threaded numerical libraries.
# Importing this module from the GPU launcher must not disable its GPU.
if __name__ == "__main__" and not _sheet_args(sys.argv[1:]):
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                "RAYON_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[key] = "1"
    os.environ["CUDA_VISIBLE_DEVICES"] = ""

import numpy as np
import orjson
from scipy.optimize import LinearConstraint, milp
from tqdm import tqdm

from checker import Checker, SIZES, aggregate
from solver._sheet import check_file, set_area

REPO = Path(__file__).resolve().parent
root = REPO / "old"
home = root / "runs" / "orders-gap0-90s"
source_commit = "7a55fff714988fb0afad5b9d04779296296b664e"
binary = Path(os.environ.get("IU_NEST_BIN") or root / "solver/target/release/nest")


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
    measure = os.getenv("IU_ORDER_TIMINGS") == "1"
    # Workers own distinct counters. Summed lane times overlap and must not
    # be added to wall time. Capture subprocess wait separately from Python.
    lanes = [Counter() for _ in cpus] if measure else None
    folder=home/path.stem
    folder.mkdir(exist_ok=True)
    data=read(path)
    fast_check=os.environ.get('IU_FAST_CHECK')=='1'
    if fast_check:
        from checker import FastChecker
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
        metrics = lanes[i] if measure else None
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
                if measure:
                    tick = time.perf_counter()
                    metrics['trials'] += 1
                problem['L']=target*ideal/goal
                inp=work/f'{trial}.json'
                out=work/f'{trial}.out'
                save(inp,problem)
                sec=min((6 if target==1 else 13) if trial<=2 else (14 if target==1 else 23),start+87-clock())
                if sec<2:break
                args=['taskset','-c',str(cpus[i]),str(binary),str(inp),str(out),'--threads','1','--seed','223','--blocks','1','--rot-step','180','--time-limit',str(sec)]
                print('trial',trial,mix,target,goal,sec,file=log,flush=True)
                if measure:
                    launched = time.perf_counter()
                    metrics['prepare_s'] += launched - tick
                try:
                    rc=subprocess.run(args,timeout=min(sec+.4,start+87.8-clock()),stdout=log,stderr=subprocess.STDOUT).returncode
                except subprocess.TimeoutExpired: rc=124
                if measure:
                    returned = time.perf_counter()
                    metrics['subprocess_s'] += returned - launched
                    metrics['nonzero_exit'] += int(rc != 0)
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
                        if measure:
                            checking = time.perf_counter()
                            metrics['convert_s'] += checking - returned
                        score=chk.check(dict(markers=[dict(marker_id=1,spreads=[1])],placements=places),mix=dict(counts))
                        if measure:
                            metrics['candidate_check_s'] += time.perf_counter() - checking
                            metrics['valid_candidates'] += int(score['valid'])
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
    if measure:
        search_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=16) as executor:
        for group in executor.map(lane,range(16)):
            for k,v in group.items():
                if k not in pool or v[0]<pool[k][0]:pool[k]=v
    if measure:
        milp_start = time.perf_counter()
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
    if measure:
        final_start = time.perf_counter()
    # Never promote cached candidate geometry to a final result in fast mode.
    total=(Checker(data,cache=False) if fast_check else chk).check(result)
    if measure:
        final_end = time.perf_counter()
    if not total['valid']:
        raise AssertionError(total['errors'])
    save(folder/'result.json',result)
    desc=dict(file=path.name,candidates=len(pool),inputs=digest(path),sources=sources,seconds=clock()-start)
    if measure:
        desc["timings"] = dict(search_wall_s=milp_start-search_start,
                               milp_and_assembly_s=final_start-milp_start,
                               final_check_s=final_end-final_start, lanes=lanes)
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

def run_orders(argv):
    global home
    warnings.filterwarnings("ignore", message="Unrecognized options detected.*")
    parser = argparse.ArgumentParser(
        description="Run the 11 orders on 16 physical CPU cores (0 mm).",
        epilog="For fixed sheets use bench.py train --help. For C++/Rust use bench.py native --help.")

    parser.add_argument('--output',type=Path,default=home)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--verify-archive',action='store_true')
    mode.add_argument('--audit',action='store_true',help='Check an existing run in --output')
    args = parser.parse_args(argv)
    home = args.output.resolve()
    if args.verify_archive:
        for archive in ('orders-gap0', 'orders'):
            print(archive)
            verify_archive(root / 'docs' / archive)
        return
    if args.audit:
        if not list(home.glob('*/record.json')):
            parser.error('No results found in the output directory')
        print(audit())
        return
    if not binary.is_absolute():
        parser.error('IU_NEST_BIN must be an absolute path')
    if not binary.is_file():
        if os.environ.get('IU_NEST_BIN'):
            parser.error(f'IU_NEST_BIN does not point to a file: {binary}')
        parser.error('Build old/solver/target/release/nest first')
    if home.exists() and any(home.iterdir()):
        parser.error('Use a new output directory for each run')
    from old.perf.gap import require_gap
    require_gap(binary, 0)
    cpus=select()
    os.sched_setaffinity(0,set(cpus))
    home.mkdir(parents=True,exist_ok=True)
    config=dict(started=now(),cpus=cpus,seed=223,budget=90,base_commit=source_commit,
                gap_mm=0,search_margin_mm=0.03,avx_requested=os.environ.get('IU_C_RUST')=='1',
                binary=digest(binary),runner=digest(Path(__file__)),checker=digest(REPO/'checker.py'))
    if os.environ.get('IU_FAST_CHECK')=='1':
        config['candidate_checker']='FastChecker'
    config['rotation_cache_requested'] = os.getenv("IU_C_ROT_CACHE") == "1"
    config['order_timings'] = os.getenv("IU_ORDER_TIMINGS") == "1"
    save(home/'config.json',config)
    for path in sorted((root/'data/orders').glob('*.json')):
        print(now(),path.name,flush=True)
        solve(path,cpus)
        print(now(),audit(),flush=True)
    assert audit()['valid_count']==11


# Shared fixed-sheet path for the main solver and the old GPU launcher.
DATA_GLOB = "data/train/set_*.json"
RUNS_DIR = "runs"
SOLVER_DIR = REPO / "solver"
DEFAULT_FILES = 20
DEFAULT_CORES_PER_JOB = 4
TIME_BUDGET = 110
TIME_LIMIT = 120


def solver_command(budget=TIME_BUDGET, seed=1, threads=2):
    """Build once before starting the benchmark clock. Cargo checks the source tree."""
    if not math.isfinite(budget) or budget <= 0:
        raise ValueError("time limit must be positive and finite")
    if not isinstance(threads, int) or threads <= 0:
        raise ValueError("threads must be positive")
    if not isinstance(seed, int) or not 0 <= seed < 1 << 64:
        raise ValueError("seed must be an unsigned 64-bit integer")
    target = SOLVER_DIR / "target"
    binary = target / "release" / "nest"
    cargo = shutil.which("cargo") or Path.home() / ".cargo/bin/cargo"
    if Path(cargo).is_file():
        subprocess.run([cargo, "build", "--locked", "--release", "--quiet", "--target-dir", target],
                       cwd=SOLVER_DIR, check=True)
    elif not binary.is_file():
        raise FileNotFoundError("Install Rust/Cargo to build solver/ or provide solver/target/release/nest")
    return [str(binary), "--time-limit", str(budget), "--seed", str(seed), "--threads", str(threads), "-v"]


def evaluate(inp, out, *, a_set=None):
    result = check_file(inp, out, a_set=a_set)
    if not result["valid"]:
        return "INVALID", result["errors"][0], None
    return "SUCCESS", "", result


def run(path, out_dir, slots, *, command=None, timeout=None):
    if timeout is None:
        timeout = TIME_LIMIT
    out = os.path.join(out_dir, os.path.basename(path))
    if Path(path).resolve() == Path(out).resolve():
        raise ValueError("input and output must be different files")
    if command is None:
        command = solver_command()
    inp = json.loads(Path(path).read_text())
    a_set = set_area(inp)
    exit_code = result = None
    cores = slots.get()
    start = time.monotonic()
    try:
        with open(out + ".log", "w") as log:
            proc = subprocess.run(["taskset", "-c", cores, *command, path, out],
                                  check=False, stderr=log, stdout=subprocess.DEVNULL, timeout=timeout)
        exit_code = proc.returncode
    except subprocess.TimeoutExpired:
        status, reason = "TIMEOUT", f"exceeded {timeout}s"
    except OSError as exc:
        status, reason = "CRASH", str(exc)
    finally:
        seconds = time.monotonic() - start
        slots.put(cores)
    if exit_code is not None:
        if seconds > timeout:
            status, reason = "TIMEOUT", f"exceeded {timeout}s"
        elif exit_code:
            status, reason = "CRASH", f"exit code {exit_code}, see solver log"
        else:
            status, reason, result = evaluate(inp, out, a_set=a_set)
    row = {
        "file": os.path.basename(path),
        "n": result["n"] if result else 0,
        "upper": int(inp["L"] * inp["W"] // a_set),
        "utilization": round(result["utilization"], 4) if result else 0.0,
        "valid": status == "SUCCESS",
        "seconds": round(seconds, 3),
        "status": status,
        "exit_code": exit_code,
        "reason": reason,
        "WA": result["WA"] if result else inp["L"] * inp["W"],
    }
    tqdm.write(str(row))
    return row, row["WA"]


def train(argv=None, *, inputs=None, output_dir=None, build=solver_command, timeout=None):
    """Use the main solver or the caller's gap-checked 1 mm binary."""
    if timeout is None:
        timeout = TIME_LIMIT
    parser = argparse.ArgumentParser(prog="bench.py train", description="Benchmark fixed sheets (1 mm).")
    parser.add_argument("count", nargs="?", type=int, default=DEFAULT_FILES)
    parser.add_argument("per_job", nargs="?", type=int, default=DEFAULT_CORES_PER_JOB)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--time-limit", type=float, default=TIME_BUDGET)
    args = parser.parse_args(argv)
    count, per_job = args.count, args.per_job
    if count <= 0 or per_job <= 0:
        parser.error("count and per_job must be positive")
    if args.time_limit > timeout:
        parser.error(f"--time-limit cannot exceed {timeout}s")
    paths = sorted(glob.glob(DATA_GLOB) if inputs is None else inputs)
    if not paths:
        parser.error(f"no inputs matched {DATA_GLOB}")
    paths = paths[:: max(1, len(paths) // count)][:count]
    cpus = sorted(os.sched_getaffinity(0))
    per_job = min(per_job, len(cpus))
    # Run the actual solver under taskset so a timeout kills the process doing the work.
    try:
        command = build(args.time_limit, args.seed, per_job)
    except ValueError as exc:
        parser.error(str(exc))
    jobs = max(1, len(cpus) // per_job)
    slots = Queue()
    for j in range(jobs):
        slots.put(",".join(map(str, cpus[j * per_job:(j + 1) * per_job])))
    out_dir = output_dir or os.path.join(RUNS_DIR, time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir)
    print(f"{len(paths)} files, {jobs} jobs x {per_job} cores -> {out_dir}", flush=True)
    Path(out_dir, "command.json").write_text(json.dumps(command))

    with ThreadPoolExecutor(jobs) as pool:
        results = list(tqdm(pool.map(lambda p: run(p, out_dir, slots, command=command, timeout=timeout), paths), total=len(paths)))

    rows = [r for r, _ in results]
    with open(os.path.join(out_dir, "results.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    print(f"total WA {sum(wa for _, wa in results):.2f}")
    print(f"mean utilization {sum(r['utilization'] for r in rows) / len(rows):.4f}")
    print(f"invalid {sum(not r['valid'] for r in rows)}, max seconds {max(r['seconds'] for r in rows)}")
    print(dict(Counter(r["status"] for r in rows)))
    if any(r["status"] != "SUCCESS" for r in rows):
        raise SystemExit(1)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] == "native":
        from solver.cutting.native.compare import main as compare
        return compare(args[1:])
    if _sheet_args(args):
        return train(args[1:] if args[0] == "train" else args)
    return run_orders(args[1:] if args and args[0] == "orders" else args)


if __name__ == "__main__":
    raise SystemExit(main())
