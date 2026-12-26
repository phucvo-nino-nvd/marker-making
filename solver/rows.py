import ctypes as ct
import math
import os
import random
import subprocess
from concurrent.futures import ThreadPoolExecutor
from time import monotonic

import orjson

from .master import order_mix, split_spreads
from .model import Shape
from .native import LIB

MAX_PIECES = 590
POOL_SIZE = 100


def library():
    lib = ct.CDLL(str(LIB / "librows.so"))
    ptr, i, f = ct.c_void_p, ct.c_int, ct.c_double
    lib.rows_create.argtypes = [f, i, ptr, ptr]
    lib.rows_create.restype = ptr
    lib.rows_destroy.argtypes = [ptr]
    lib.rows_destroy.restype = None
    lib.rows_pack.argtypes = [ptr, i, ptr, ct.c_uint64, i, i, f, ptr]
    lib.rows_pack.restype = f
    return lib


def mixes(job, rng, cap, opening):
    singles = [tuple(int(i == k) for i in range(len(job.order))) for k in range(len(job.order))]
    if opening:
        yield from singles
        for n in rng.sample(range(2, cap + 1), min(4, cap - 1)):
            yield order_mix(job.order, n)
    while True:
        n = rng.randint(max(2, cap // 3), cap)
        weights = [rng.expovariate(1) if rng.random() < .75 else 0 for _ in job.order]
        if not any(weights):
            weights = job.order
        yield order_mix(weights, n)


def make_rows(job, shapes, lib, cap, seed, deadline, stop, opening):
    rng = random.Random(seed)
    counts = (ct.c_int * len(shapes))(*(len(s.points) for s in shapes))
    points = (ct.c_double * (2 * sum(counts)))(*(x for s in shapes for v in s.points for x in v))
    table = lib.rows_create(job.W, len(shapes), counts, points)
    best = {}
    if not table:
        return best
    try:
        for mix in mixes(job, rng, cap, opening):
            left = deadline - monotonic()
            if left < .005 or stop():
                break
            if any(n > d for n, d in zip(mix, job.order)):
                continue
            items = job.items(mix)
            n = len(items)
            if not 4 <= n <= MAX_PIECES:
                continue
            data = (ct.c_int * (4 * n))(*(x for i, sid, rot in items for x in
                    (i, 0 if rot == 1 else -1, 0, sid if job.mode == "per_set_one_way" else -1)))
            poses = (ct.c_double * (3 * n))()
            style = 64 if sum(mix) == 1 else rng.choice((16, 17, 17, 64))
            length = lib.rows_pack(table, n, data, rng.getrandbits(63), style, rng.choice((54, 62)),
                                   min(.155, left), poses)
            if 0 < length <= (job.max_length or math.inf) and (mix not in best or length < best[mix][0]):
                best[mix] = length, [(poses[k], poses[k+1], int(poses[k+2])) for k in range(0, 3*n, 3)]
    finally:
        lib.rows_destroy(table)
    return best


def compress(job, shapes, mix, row, seed, deadline, stop):
    length, poses = row
    items = [(i, -1 if job.mode == "free_180" else pose[2])
             for (i, _, _), pose in zip(job.items(mix), poses)]
    seconds = deadline - monotonic()
    if seconds < .1 or stop():
        return row
    packet = orjson.dumps(dict(W=job.W, shapes=[s.points for s in shapes], items=items,
                               initial=poses, seed=seed, threads=1, seconds=seconds))
    with subprocess.Popen([LIB / "strip"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=dict(os.environ, RAYON_NUM_THREADS="1")) as child:
        try:
            while True:
                try:
                    output, _ = child.communicate(packet, timeout=.1)
                    break
                except subprocess.TimeoutExpired:
                    packet = None
                    if stop() or monotonic() > deadline + .15:
                        child.kill()
                        output, _ = child.communicate()
                        break
        finally:
            if child.poll() is None:
                child.kill()
    for line in reversed(output.splitlines()):
        try:
            result = orjson.loads(line)
        except orjson.JSONDecodeError:
            continue
        if len(result["poses"]) == len(items) and 0 < result["length_mm"] < length:
            return result["length_mm"], result["poses"]
    return row


def choose(order, pool, warm, seconds, threads):
    from ortools.sat.python import cp_model

    model = cp_model.CpModel()
    layers = {}
    for mix in pool:
        upper = min(d // n for n, d in zip(mix, order) if n)
        layers[mix] = model.new_int_var(0, upper, "")
        if warm:
            model.add_hint(layers[mix], warm.get(mix, 0))
    for i, target in enumerate(order):
        model.add(sum(m[i] * h for m, h in layers.items()) == target)
    model.minimize(sum(round(pool[m][0] * 1000) * h for m, h in layers.items()))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_workers = min(4, threads)
    if solver.solve(model) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return warm
    plan = {m: solver.value(h) for m, h in layers.items() if solver.value(h)}
    if warm and cost(pool, warm) <= cost(pool, plan):
        return warm
    return plan


def cost(pool, plan):
    return sum(pool[m][0] * h for m, h in plan.items())


def export(job, shapes, pool, plan):
    markers, placements = [], []
    for mid, (mix, layers) in enumerate(plan.items(), 1):
        markers.append(dict(marker_id=mid, spreads=split_spreads(layers, job.max_plies)))
        for (i, sid, _), pose in zip(job.items(mix), pool[mix][1]):
            s = shapes[i]
            placements.append(dict(marker_id=mid, set_id=sid + 1, size=s.size,
                                   piece_id=s.pid, vertices=s.vertices(pose)))
    return dict(markers=markers, placements=placements)


def search(job, seconds, threads, seed, stop=None):
    cap = min(sum(job.order), job.max_sets or 32, 32, MAX_PIECES // job.pcs)
    if job.max_length:
        cap = min(cap, int(job.max_length * job.W / min(job.areas)))
    if cap < 2 or cap * job.pcs < 4 or seconds < 5 or job.angle_locks or (stop and stop()):
        return None, {}
    stop = stop or (lambda: False)
    deadline = monotonic() + seconds
    shapes = [Shape.read(p) for p in job.pieces]
    if not os.access(LIB / "strip", os.X_OK):
        raise FileNotFoundError(LIB / "strip")
    lib = library()
    rng = random.Random(seed)

    def ideal(m):
        return sum(n * a for n, a in zip(m, job.areas)) / job.W

    pool, plan, attempts, wins = {}, {}, {}, 0
    baseline = None
    compression_mm = 0.0
    with ThreadPoolExecutor(max_workers=threads) as workers:
        while deadline - monotonic() > .5 and not stop():
            end = min(deadline - .3, monotonic() + min(2., seconds * .1))
            futures = [workers.submit(make_rows, job, shapes, lib, cap, rng.getrandbits(63), end, stop, not pool)
                       for _ in range(threads)]
            for future in futures:
                for mix, row in future.result().items():
                    if mix not in pool or row[0] < pool[mix][0]:
                        pool[mix] = row
            if stop() or not pool:
                break
            ranked = sorted(pool, key=lambda m: pool[m][0] / ideal(m))
            singles = [m for m in ranked if sum(m) == 1]
            keep = dict.fromkeys([*plan, *singles, *ranked[:POOL_SIZE]])
            pool = {m: pool[m] for m in keep}
            plan = choose(job.order, pool, plan, .25, threads)
            if not plan:
                continue
            before = cost(pool, plan)
            if baseline is None:
                baseline = before

            def priority(m):
                weight = plan.get(m, 0) * pool[m][0] / before
                return (1 + weight * 20) * ideal(m) / pool[m][0] / (1 + attempts.get(m, 0))
            batch = sorted(pool, key=priority, reverse=True)[:threads]
            end = min(deadline, monotonic() + 4.)
            jobs = {m: workers.submit(compress, job, shapes, m, pool[m], rng.getrandbits(63), end, stop)
                    for m in batch}
            for m, future in jobs.items():
                attempts[m] = attempts.get(m, 0) + 1
                row = future.result()
                if row[0] < pool[m][0]:
                    pool[m] = row
                    wins += 1
            compression_mm += before - cost(pool, plan)
    if not plan or stop():
        return None, {}
    plan = choose(job.order, pool, plan, .25, threads)
    stats = dict(mixes=len(pool), compressed=sum(attempts.values()), improved=wins,
                 initial_mm=baseline, final_mm=cost(pool, plan), compression_mm=compression_mm)
    return export(job, shapes, pool, plan), stats
