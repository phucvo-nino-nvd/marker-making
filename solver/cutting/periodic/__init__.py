"""Single-ply periodic search for large orders without cutting-table limits."""

import os
import time
from dataclasses import dataclass
from pathlib import Path

from .. import strip


@dataclass(frozen=True)
class Options:
    """Only a local caller can supply files or change native concurrency."""

    seed_report: dict | None = None
    workers: int = 2
    bands: tuple[Path, ...] = ()
    save_bands: Path | None = None
    uniform_seams: bool = False

    def __post_init__(self):
        if type(self.workers) is not int or not 1 <= self.workers <= 32:
            raise ValueError("Chọn từ 1 đến 32 tiến trình ghép dải.")


def eligible(session):
    order = session.order
    return (
        not session.single
        and session.initial is None
        and not session.constraints
        and not session.angles
        and not order.limits
        and order.rotation == "free"
        and not order.turn
        and session.req.get("device", "cpu") == "cpu"
        and strip.available()
        and (
            session.periodic != Options()
            or (
                session.duration >= 60
                and sum(a * b for a, b in zip(order.counts, order.demand)) >= 500
            )
        )
    )


def seed(session):
    """Check each layout against this input. Ignore stored ranks, limits and scores."""
    report = session.periodic.seed_report
    if not isinstance(report, dict):
        raise TypeError("Cần báo cáo hoặc kết quả giác sơ đồ hợp lệ.")
    entries = report.get("candidates", [{"result": report}])
    if not isinstance(entries, list):
        raise TypeError("Danh sách phương án không hợp lệ.")
    for i, entry in enumerate(entries):
        if isinstance(entry, dict) and "result" in entry:
            session.accept("Phương án ban đầu", entry["result"], ("seed", i))
    if not session.accepted:
        raise ValueError("Không có phương án ban đầu hợp lệ cho đơn hàng này.")


def run(session, planner):
    if session.periodic.seed_report is not None:
        seed(session)
    else:
        # Publish a usable cutting plan early, even when native search times out.
        until = session.deadline
        try:
            session.deadline = min(until, session.start + min(60.0, session.duration * 0.25))
            planner(session).run()
        finally:
            session.deadline = until
    if not session.accepted or session.stop() or session.left() < 3:
        return

    from .assembly import layout, leftovers, result, sequence, verified_blocks
    from .pricing import Pool
    from .selection import choose
    from .squeeze import shorten

    workers = min(
        session.periodic.workers,
        len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1,
    )
    order = session.order
    pool = Pool(order, [row for _, _, row in session.accepted], session.seed)
    for path in session.periodic.bands:
        pool.load(path)
    if not (pool.windows or pool.bands):
        return
    # The independent check involves every physical copy in the order.
    check_time = max(0.3, pool.full.sum() * 0.00038)
    budget = session.left() - check_time
    if budget <= 1:
        return
    started = time.monotonic()
    rounds = (0.6, 0.2, 0.2) if budget >= 90 else (1.0,)
    picked = {}
    share = 0.0
    for part in rounds:
        if session.stop():
            return
        if not pool.need.any():
            pool.need = pool.full.copy()
        pool.generate(workers, started + budget * (share + 0.60 * part), session.stop)
        share += 0.70 * part
        picked = choose(
            pool,
            picked,
            started + budget * share,
            session.stop,
            uniform=session.periodic.uniform_seams,
        )
    if session.periodic.save_bands:
        pool.save(session.periodic.save_bands)
    if not picked or session.stop():
        return
    blocks = verified_blocks(pool, picked)
    rest = leftovers(pool, workers, started + budget * 0.85, session.stop)
    if rest is None or session.stop():
        return
    blocks.extend(rest)
    deadline = min(time.monotonic() + 12.0, started + budget * 0.92)
    seq = sequence(pool, blocks, deadline, session.stop)
    if not seq or session.stop():
        return
    rows, spots = layout(pool, blocks, seq)

    def offer(poses):
        length = max(x + pool.w[t] for t, x, _, _ in poses)
        best = session.accepted[0][2]["score"]["length_mm"]
        if length < best - 1e-7 and not session.stop():
            session.accept("Ghép dải lặp", result(order, poses), ("periodic",))

    offer(rows)
    if session.left() > check_time + 1 and not session.stop():
        squeezed = shorten(pool, rows, spots, workers, session.deadline - check_time, session.stop)
        if squeezed is not rows:
            offer(squeezed)
