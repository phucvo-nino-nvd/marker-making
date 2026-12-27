"""Run the benchmark's Rust order engine within an interactive time budget."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import math
import os
from pathlib import Path
import subprocess
import tempfile
import time

import orjson

from perf.gap import require_gap
from . import master, nest, periodic
from .planner import Planner


def supports(session):
    # The sheet adapter has no way to express locks, per-piece angle rules,
    # table limits or other rotation modes. Keep those on their native paths.
    return (not session.single and session.initial is None and not session.constraints
            and not session.angles and not session.order.limits and session.rotation == "free"
            and session.req.get("device", "cpu") == "cpu" and session.periodic == periodic.Options())


def _workers():
    available = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
    parallel = max(1, int(os.getenv("CUTTING_PARALLEL", "2")))
    return min(16, max(1, available // parallel))


def _trial(session, binary, lane, folder, seconds):
    # Each lane has independent files. A timed-out trial may already have
    # published a complete checkpoint, but never reuse an older trial's file.
    inp, out = folder / "sheet.json", folder / "placements.json"
    out.unlink(missing_ok=True)
    problem = lane.problem()
    # A short interactive run may only get one pass. A 0°/180° piece can
    # never fit a shorter sheet than its own horizontal extent.
    widest = max(p.width for p in session.order.shapes if p.size in lane.mix)
    problem["L"] = max(problem["L"], widest + .03)
    inp.write_bytes(orjson.dumps(problem))
    seconds = min(seconds, lane.seconds(), session.left())
    if seconds <= 0 or session.stop():
        return []
    args = lane.command(binary, inp, out, seconds, session.seed)
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, env=dict(os.environ, CUDA_VISIBLE_DEVICES="",
                                                              RAYON_NUM_THREADS="1")) as child:
        deadline = min(session.deadline, time.monotonic() + seconds + .4)
        while child.poll() is None:
            left = deadline - time.monotonic()
            if left <= 0 or session.stop():
                child.kill()
                child.wait()
                break
            try:
                child.wait(timeout=min(left, .1))
            except subprocess.TimeoutExpired:
                continue
    if not out.is_file():
        raise OSError(f"nest exited {child.returncode} without a checkpoint")
    return orjson.loads(out.read_bytes())["placements"]


def _combine(session, pool):
    assembled = nest.combine(pool, session.order.demand, min(.6, max(.01, session.left())))
    if not assembled:
        return
    result, sources = assembled
    used = sum(s["source"] == "nest" for s in sources)
    if not used:
        return
    signature = tuple((s["mix"], s["layers"]) for s in sources)
    session.accept("Phối cỡ · Rust", result, ("nest", signature), nest_used=used)


def _search(session, binary, pool, directory):
    jobs = [nest.Lane(session.order.inp, session.checker, mix, target)
            for mix, target in nest.lanes(session.checker)]
    for i in range(len(jobs)):
        (directory / str(i)).mkdir()
    workers = _workers()
    reserve = min(.75, session.duration * .08)
    empty_passes = 0
    with ThreadPoolExecutor(max_workers=workers) as executor:
        while session.left() > reserve + .04 and not session.stop():
            initial_count = session.stats["nest_markers"]
            failures = 0
            for first in range(0, len(jobs), workers):
                remaining = session.left() - reserve
                if remaining <= .04 or session.stop():
                    return
                waves = math.ceil((len(jobs) - first) / workers)
                seconds = min(remaining, max(.5, remaining / waves))
                futures = [(lane, executor.submit(_trial, session, binary, lane,
                                                   directory / str(i), seconds))
                           for i, lane in enumerate(jobs[first:first + workers], first)]
                changed = False
                for lane, task in futures:
                    if session.stop() or session.left() <= 0:
                        return
                    session.stats["nest_trials"] += 1
                    n, length = 0, None
                    try:
                        counts, rows = lane.convert(task.result())
                    except (OSError, KeyError, TypeError, ValueError):
                        # Ignore incomplete or malformed external checkpoints.
                        failures += 1
                        rows = []
                    if rows:
                        candidate = dict(markers=[dict(marker_id=1, spreads=[1])], placements=rows)
                        score = session.checker.check(candidate, mix=dict(counts))
                        if score["valid"]:
                            session.stats["nest_markers"] += 1
                            n = counts[next(iter(lane.mix))]
                            length = score["length_mm"]
                            changed |= nest.remember(pool, counts, length, rows, "nest")
                    lane.advance(n, length)
                if changed and not session.stop() and session.left() > 0:
                    _combine(session, pool)
            # A broken binary or a geometrically impossible set must not
            # trigger a tight respawn loop until a long deadline expires.
            empty_passes = empty_passes + 1 if session.stats["nest_markers"] == initial_count else 0
            if failures == len(jobs) or empty_passes >= 4:
                return


def run(session):
    """Publish a checked starter immediately, then optimise with Rust and MILP."""
    binary = nest.order_binary()
    if not binary.is_absolute() or not binary.is_file():
        if os.environ.get("IU_NEST_BIN"):
            raise ValueError("IU_NEST_BIN phải là đường dẫn tuyệt đối đến nest 0 mm.")
        session.engine_warning = "Chưa có nest 0 mm. Đang dùng bộ lập kế hoạch dự phòng."
        return session.run()
    if session.stop():
        raise ValueError("Đã dừng lập kế hoạch.")
    require_gap(binary, 0, timeout=max(.1, min(2., session.left())))
    session.engine = "nest"
    starter = Planner(session, cooperative=False)
    for mix in starter.units:
        if session.stop():
            raise ValueError("Đã dừng lập kế hoạch.")
        session.order.validate_mix(mix)
        starter.quick(mix, [0])
    # A single long part can make the one-set plan waste most of the roll.
    # Supply a few cheap multi-set columns even if the user stops early.
    until = min(.15, session.duration * .06)
    for mix in master.proposed_mixes(session.order, 8, starter.rng):
        if session.elapsed() >= until or session.stop():
            break
        starter.quick(mix, [0])
    if not session.stop() and session.left() > 0:
        starter.alternatives()
    pool = {mix: (layout.length, layout.rows, "starter") for mix, layout in starter.cols.items()}
    with tempfile.TemporaryDirectory(prefix="nest-order-") as folder:
        _search(session, binary, pool, Path(folder))
    if not session.stats["nest_markers"]:
        session.engine_warning = "Chưa nhận được sơ đồ Rust hợp lệ. Đang dùng phương án khởi tạo."
    return session.response(final=True)
