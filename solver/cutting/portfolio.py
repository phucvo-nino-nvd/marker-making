"""Race B911 + NFP2 and Rustification, one 16-core allocation per solver."""
from contextlib import contextmanager
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

import orjson

from . import strip

ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / "solver/target/b911/release"
RUST = ROOT / "solver/target/rustification/release/nest"
MIN_SECONDS = 8
NAMES = {"b911": "B911 + NFP2", "rustification": "Rustification"}


def rust_only():
    return bool(os.environ.get("IU_NEST_BIN")) or os.environ.get("IU_ORDER_ENGINE") == "rust"


def rust_binary():
    return Path(os.environ.get("IU_RUSTIFICATION_BIN") or RUST).resolve()


def slots():
    """Select one hardware thread per physical core, including on restricted cpusets."""
    if not hasattr(os, "sched_getaffinity"):
        return []
    cores = {}
    for cpu in sorted(os.sched_getaffinity(0)):
        siblings = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list")
        try:
            cores.setdefault(siblings.read_text().strip(), cpu)
        except OSError:
            return []
    ids = list(cores.values())
    return [ids[i:i+32] for i in (0, 32) if len(ids) >= i + 32]


def ready():
    files = ("nest", "libpopulation.so", "libtxnfp.so", "libreduced.so", "libfinal.so")
    return (strip.available() and os.access(rust_binary(), os.X_OK) and
            all((NATIVE / name).is_file() for name in files))


@contextmanager
def reserve(available, stop):
    """Coordinate separate CLI, web and benchmark processes in this checkout."""
    import fcntl
    folder = ROOT / "solver/target/order-slots"
    folder.mkdir(parents=True, exist_ok=True)
    while not stop():
        for i, cpus in enumerate(available):
            with (folder / f"{i}.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                original = os.sched_getaffinity(0)
                os.sched_setaffinity(0, cpus)
                try:
                    yield cpus
                finally:
                    os.sched_setaffinity(0, original)
                return
        time.sleep(.05)
    raise ValueError("Đã dừng lập kế hoạch.")


def launch(name, cpus, folder, session):
    rust_flags = "1" if name == "rustification" else "0"
    env = dict(os.environ, PYTHONHASHSEED="0",
               OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1",
               NUMEXPR_NUM_THREADS="1", RAYON_NUM_THREADS="2" if name == "b911" else "1",
               IU_C_RUST=rust_flags, IU_C_ROT_CACHE=rust_flags, IU_FAST_CHECK="1", IU_ORDER_TIMINGS="1",
               IU_NEST_BIN=str(rust_binary()), FINAL_LIB_DIR=str(NATIVE))
    cmd = ["taskset", "-c", ",".join(map(str, cpus)), sys.executable, "-B", "-m",
           "solver.cutting.order_worker", name, str(folder), str(session.start),
           str(session.duration), str(session.seed)]
    with (folder / (name + ".log")).open("wb") as log:
        return subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=log,
                                stdin=subprocess.DEVNULL, start_new_session=True)


def terminate(process):
    # The worker owns a private process group, including the native search binaries.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def run(session, directory=None):
    available = slots()
    if not available or not ready() or session.duration < MIN_SECONDS:
        raise ValueError("Portfolio requires 32 physical cores, both builds and at least 8 seconds")
    queued = time.monotonic()
    with reserve(available, session.stop) as cpus:
        # Queueing consumes no search budget.
        wait = time.monotonic() - queued
        session.start += wait
        session.deadline += wait
        if directory is not None:
            return race(session, cpus, directory)
        with tempfile.TemporaryDirectory(prefix="order-") as work:
            return race(session, cpus, Path(work))


def race(session, cpus, folder):
    session.engine = "portfolio"
    allocation = {"b911": cpus[:16], "rustification": cpus[16:]}
    report = dict(cpus=allocation, started=time.time(), checked={}, errors={})
    (folder / "input.json").write_bytes(orjson.dumps(session.order.inp))
    active = {}
    seen = {}
    try:
        for name, ids in allocation.items():
            active[name] = launch(name, ids, folder, session)
        while active and not session.stop() and session.left() > .08:
            for name, child in list(active.items()):
                rc = child.poll()
                path = folder / (name + ".json")
                # B911 publishes its best plan atomically during search.
                if path.exists() and seen.get(name) != path.stat().st_mtime_ns:
                    seen[name] = path.stat().st_mtime_ns
                    try:
                        result = orjson.loads(path.read_bytes())
                        used = len(result["markers"]) if name == "rustification" else 0
                        if session.accept(NAMES[name], result, name, nest_used=used):
                            row = next(row for _, k, row in session.accepted if k == name)
                            report["checked"][name] = dict(util_pct=row["score"]["utilization_pct"],
                                                           seconds=session.elapsed())
                    except (ValueError, TypeError, KeyError, IndexError) as exc:
                        report["errors"][name] = str(exc)[:200]
                if rc is not None:
                    del active[name]
                    if rc or name not in report["checked"]:
                        report["errors"][name] = f"exit={rc}, check {name}.log"
            if active:
                time.sleep(min(.04, max(0, session.left() - .08)))
    finally:
        for name, child in active.items():
            terminate(child)
            report["errors"][name] = "stopped or timed out"
    if report["errors"]:
        session.engine_warning = "Lỗi hoặc hết giờ: " + ", ".join(report["errors"])
    if not session.accepted:
        raise RuntimeError(f"No valid order before deadline: {report['errors']}")
    record = folder / "input/record.json"
    if record.is_file():
        lanes = orjson.loads(record.read_bytes()).get("timings", {}).get("lanes", [])
        session.stats["nest_trials"] = sum(lane.get("trials", 0) for lane in lanes)
        session.stats["nest_markers"] = sum(lane.get("valid_candidates", 0) for lane in lanes)
    report["winner"] = session.accepted[0][1]
    report["elapsed_s"] = session.elapsed()
    response = session.response(final=True)
    response["portfolio"] = report
    return response
