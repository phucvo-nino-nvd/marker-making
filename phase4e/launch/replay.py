"""Paired cold style-14 calls under one UUID lease, with a warm-context repeat."""
import argparse
import ctypes as ct
import fcntl
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import monotonic_ns

from order_profile.native_replay import marker, TIMEOUT
from phase4e.gpu.audit import FIELDS
from phase4e.gpu.gate import runtime_uuid
from solver.cutting import device
from .build import ARMS, CPU, GPU, digest, verify

KEYS = ("pose_sha256", "probes", "pairs", "profiles", "evals", "length_mm")


def lock_path():
    uuid = device.configured()
    root = Path(os.environ.get("IU_CUDA_GATES", ""))
    if not uuid or not root.is_absolute():
        raise ValueError("Set one full GPU UUID, CUDA_VISIBLE_DEVICES and shared absolute gates")
    return root/uuid/"0"


def claim(fd, *, parent):
    # pass_fds shares the original open file description (and flock).
    # Never explicitly unlock from a child. Parent death cannot orphan an
    # active unprotected GPU call while a child still owns this descriptor.
    if not os.path.samestat(os.fstat(fd), lock_path().stat()):
        raise RuntimeError("Wrong lock descriptor")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    uuid = device.configured()
    state = device.verify(uuid, max_util=20 if parent else None)
    if ("A100" not in state["name"] or state["capability"] != "8.0"
            or state["free_mib"] < 2048 or state["free_mib"]+state["used_mib"] < 75000):
        raise RuntimeError("Expected a free A100 80 GB")
    return state


def library(directory, arm):
    if arm in ARMS:
        return directory/(arm+".so")
    return {"cpu":CPU, "deployed":GPU}[arm]/"libcutting.so"


def child(directory, folder, seed, levels, cpu, arm, fd):
    from unittest.mock import patch
    from solver.cutting import native
    from solver.cutting.model import by_size
    from solver.cutting.solver import simple_marker

    if os.sched_getaffinity(0) != {cpu}:
        raise RuntimeError("CPU affinity mismatch")
    gpu = arm != "cpu"
    if gpu:
        claim(fd, parent=False)
    meta, order, checker, mix, items, initial = marker(folder, 45)
    libpath = library(directory, arm)
    with patch.object(native, "LIB", libpath):
        worker = native.Native(order)
    lib = worker.lib
    if gpu:
        grant = lib.iu_4e_grant
        grant.argtypes, grant.restype = [ct.c_void_p, ct.c_int], None
        read = lib.iu_gpu_stats
        read.argtypes, read.restype = [ct.c_void_p, ct.c_void_p], ct.c_int
    if arm in ARMS:
        lib.iu_e_rng.argtypes, lib.iu_e_rng.restype = [], ct.c_char_p
    n, data = len(items), worker.encode(items)
    poses = ct.c_double*(3*n)
    warm = poses(*(v for i, item in enumerate(items) for v in (item.lock or initial[i])))
    rows = []
    previous = dict.fromkeys(FIELDS, 0)
    for phase in ("cold", "repeat"):
        out, stats = poses(), (ct.c_double*16)()
        start = monotonic_ns()
        if gpu and phase == "cold" and runtime_uuid() != device.configured():
            raise RuntimeError("CUDA identity mismatch")
        ready = monotonic_ns()
        if gpu:
            grant(worker.ptr, 1)
        try:
            rc = lib.iu_search(worker.ptr, n, data, warm, seed, 14, levels, TIMEOUT, out, stats)
            done = monotonic_ns()
        finally:
            if gpu:
                grant(worker.ptr, 0)
        end = monotonic_ns()
        if rc != 1 or stats[5] or done-ready >= TIMEOUT*1e9:
            raise RuntimeError((folder.name, arm, phase, "search failed or timed out", rc))
        trial = [(out[3*i], out[3*i+1], int(out[3*i+2])) for i in range(n)]
        result = checker.check(simple_marker(mix, order, items, trial), rotation="free", mix=by_size(mix))
        if not result["valid"]:
            raise ValueError((folder.name, arm, result["errors"]))
        row = dict(phase=phase, ns=end-start, driver_ns=ready-start, search_ns=done-ready,
                   release_ns=end-done, pose_sha256=digest(bytes(out)), length_mm=result["length_mm"],
                   **dict(zip(KEYS[1:5], map(int, stats[:4]))))
        if arm in ARMS:
            row.update(rng_sha256=digest(lib.iu_e_rng()), count_launches=int(stats[6]),
                       peak_words=int(stats[7]), peak_rows=int(stats[8]))
        if gpu:
            counters = (ct.c_uint64*len(FIELDS))()
            if read(worker.ptr, counters) != 1:
                raise RuntimeError("Could not read GPU statistics")
            current = dict(zip(FIELDS, counters))
            # profiles is a per-cache gauge. Other values are cumulative.
            row["gpu"] = {k:(v if k == "profiles" else v-previous[k]) for k,v in current.items()}
            previous = current
        rows.append(row)
    return dict(arm=arm, meta=meta, binary=digest(libpath.read_bytes()), rows=rows)


def validate_run(run, base, immediate):
    arm = run["arm"]
    if run["meta"] != base["meta"] or len(run["rows"]) != 2:
        raise ValueError("Changed marker or number of calls")
    for index, row in enumerate(run["rows"]):
        ref, pair = base["rows"][index], immediate["rows"][index]
        mismatch = [k for k in (*KEYS, "phase") if row[k] != ref[k]]
        if arm in ARMS and row["rng_sha256"] != pair["rng_sha256"]:
            mismatch.append("rng_sha256")
        if mismatch:
            raise ValueError((arm, index, mismatch))
        if arm == "cpu":
            continue
        counters = row["gpu"]
        if (counters["success"] <= 0 or counters["errors"]
                or counters["attempts"] != counters["success"]+counters["fallback"]
                or min(counters[k] for k in ("gpu_us", "h2d_bytes", "d2h_bytes")) <= 0
                or any(counters[k] != pair["gpu"][k] for k in FIELDS if k != "gpu_us")):
            raise ValueError((arm, index, "CUDA work mismatch", counters, pair["gpu"]))
        if arm == "immediate" and row["count_launches"] != counters["success"]:
            raise ValueError("Control must launch once per placement")
        if arm == "deferred" and not (0 < row["count_launches"] <= counters["success"]
                                      and 0 < row["peak_words"] <= 4*1024*1024
                                      and 0 < row["peak_rows"] <= 65536):
            raise ValueError("Invalid launch count or buffer bound")


def measure(args, name, index, fd):
    folder = args.fixtures/name
    runs = []
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    for key in list(env):
        if key.startswith(("IU_D_", "IU_E_")):
            env.pop(key)

    def launch(arm):
        gpu = arm != "cpu"
        cmd = ["taskset", "-c", str(args.cpu), sys.executable, "-B", "-m", "phase4e.launch.replay",
               "--child", str(args.directory), str(folder), str(args.seed), str(args.levels),
               str(args.cpu), arm, str(fd if gpu else -1)]
        start = monotonic_ns()
        proc = subprocess.run(cmd, pass_fds=(fd,) if gpu else (), check=True, stdout=subprocess.PIPE,
                              timeout=2*TIMEOUT+60,
                              env=env if gpu else dict(env, CUDA_VISIBLE_DEVICES="", IU_CUDA="0"))
        wall = monotonic_ns()-start
        data = json.loads(proc.stdout)
        if data["binary"] != digest(library(args.directory, arm).read_bytes()):
            raise ValueError("Wrong binary")
        return dict(data, wall_ns=wall)

    base, deployed = launch("cpu"), launch("deployed")
    for rep in range(args.repeats):
        sequence = ARMS if (index+rep) % 2 == 0 else ARMS[::-1]
        pair = {arm:launch(arm) for arm in sequence}
        first = pair["immediate"]
        for run in (deployed, *pair.values()):
            validate_run(run, base, first)
        if runs:
            validate_run(first, base, runs[0]["arms"]["immediate"])
        runs.append(dict(sequence=sequence, arms=pair))
    return dict(order=name, cpu=base, deployed=deployed, pairs=runs)


def summary(samples):
    def rollup(i, arm):
        rows = [[p["arms"][arm]["rows"][i] for p in s["pairs"]] for s in samples]
        result = {k:sum(median(r[k] for r in group) for group in rows)/1e6
                  for k in ("ns", "driver_ns", "search_ns", "release_ns")}
        result = {("elapsed_ms" if k == "ns" else k.replace("_ns","_ms")):v
                  for k,v in result.items()}
        result.update(count_launches=sum(g[0]["count_launches"] for g in rows),
                      tile_launches=sum(g[0]["gpu"]["success"] for g in rows),
                      peak_words=max(g[0]["peak_words"] for g in rows),
                      peak_rows=max(g[0]["peak_rows"] for g in rows))
        return result
    report = {}
    for i, phase in enumerate(("cold", "repeat")):
        item = {a:rollup(i, a) for a in ARMS}
        item["speedup"] = item["immediate"]["elapsed_ms"]/item["deferred"]["elapsed_ms"]
        item["search_speedup"] = item["immediate"]["search_ms"]/item["deferred"]["search_ms"]
        report[phase] = item
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--orders", nargs="+", default=["228","IN51"])
    parser.add_argument("--seed", type=int, default=223)
    parser.add_argument("--levels", type=int, default=48)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--repeats", type=int, default=2)
    args = parser.parse_args()
    if (args.output.exists() or args.cpu not in os.sched_getaffinity(0)
            or len(set(args.orders)) != len(args.orders)
            or not set(args.orders) <= {p.stem for p in Path("data/orders").glob("*.json")}
            or args.repeats < 2 or args.repeats % 2 or not 1 <= args.levels <= 1024
            or not 0 <= args.seed < 2**63):
        parser.error("Use fresh output, allowed CPU, distinct orders, valid seed/levels, even repeats >= 2")
    metadata = verify(args.directory)
    path = lock_path()
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    samples = []
    with path.open("a+b") as lease:
        state = claim(lease.fileno(), parent=True)
        for index, name in enumerate(args.orders):
            samples.append(measure(args, name, index, lease.fileno()))
            print("matched", name, flush=True)
    state["uuid_sha256"] = digest(state.pop("uuid").encode())
    report = dict(seed=args.seed, levels=args.levels, cpu=args.cpu, orders=args.orders,
                  repeats=args.repeats, checkpoint_s=45, device=state, build=metadata,
                  samples=samples, summary=summary(samples))
    with args.output.open("x") as out:
        json.dump(report, out, indent=2, allow_nan=False)
        out.write("\n")
    print(json.dumps(report["summary"]))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        directory, folder, seed, levels, cpu, arm, fd = sys.argv[2:]
        print(json.dumps(child(Path(directory), Path(folder), int(seed), int(levels), int(cpu),
                               arm, int(fd)), allow_nan=False))
    else:
        main()
