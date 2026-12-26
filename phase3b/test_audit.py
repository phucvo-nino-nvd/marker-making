"""Cross-arm regression tests with a real planner, checker and publication path."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from order_profile.timing import Timings
from order_profile.verify import _verify_response
from phase3b.audit_results import digest, inspect, pool, pooled_hit
from solver.cutting.checker import Checker
from solver.cutting.cooperate import Duet
from solver.cutting.planner import Layout, Planner
from solver.cutting.solver import Session


MIX = (1, 0, 0, 0)
SQUARES = dict(W=12, order={"S": 4}, pieces=[
    dict(size="S", id="A", quantity=5, vertices=[[0, 0], [10, 0], [10, 10], [0, 10]])
])


def row(step, y=0):
    return [(i * step, y, 0) for i in range(5)]


def planner(data, duet, check, publish=None):
    return Planner(Session(dict(input=data, seconds=45, task="order", device="cpu",
                                profile_pair=True, profile_duet=duet, profile_check=check),
                           publish=publish))


class Audit(unittest.TestCase):
    def check_reply(self, response, order):
        report = _verify_response(json.dumps(response), Checker(order, cache=False))
        self.assertTrue(report["valid"], report["errors"])
        return [c["result"] for c in response["candidates"]]

    def test_real_order_split_alternatives_survive_repeated_refresh(self):
        data = json.loads(Path("data/orders/dev3-105-pcs.json").read_bytes())
        expected = None
        for duet in (False, True):
            for check in (False, True):
                with self.subTest(duet=duet, check=check):
                    p = planner(data, duet, check)
                    p.quick(p.units[0], (0, 1, 2))
                    p.alternatives()
                    for _ in range(2):
                        p.touched.update(p.units)
                        p.refresh()
                    response = p.s.response()
                    results = self.check_reply(response, data)
                    self.assertEqual(len({r["score"]["length_mm"] for r in response["candidates"]}), 1)
                    self.assertEqual(len({tuple(r["markers"][0]["spreads"]) for r in results}), 3)
                    if expected is None:
                        expected = results
                    self.assertEqual(results, expected)

    def test_same_score_different_positions_and_exact_duplicate(self):
        p = planner(SQUARES, True, True)
        p.items[MIX] = p.order.items(MIX)
        self.assertTrue(p.update(MIX, row(12)))
        p.refresh()
        for y, wanted in ((0, False), (1, True), (2, True)):
            poses = row(12, y)
            alt = Layout(MIX, poses, p.order.placements(1, p.items[MIX], poses), 58)
            self.assertEqual(p.emit(p.warm, "alternative", alt=alt), wanted)
        self.check_reply(p.s.response(), SQUARES)

    @unittest.skipUnless(os.name == "posix", "Duet uses POSIX nonblocking pipes")
    def test_shorter_invalid_then_borderline_legal_publication(self):
        for duet in (False, True):
            for check in (False, True):
                with self.subTest(duet=duet, check=check):
                    replies = []
                    p = planner(SQUARES, duet, check, replies.append)
                    p.items[MIX] = p.order.items(MIX)
                    self.assertTrue(p.update(MIX, row(12)))
                    p.refresh()
                    p.alternatives()
                    self.assertEqual(len(p.s.accepted), 3)
                    replies.clear()
                    p.s.elapsed = lambda: 19.
                    p.duet.next_row = 100.
                    # Output buffered just before child exit. The shortest row
                    # overlaps by 0.010001 mm, the next by exactly 0.01 mm.
                    child = Mock(returncode=0)
                    child.wait.return_value = child.poll.return_value = 0
                    r, w = os.pipe()
                    with os.fdopen(w, "wb") as out:
                        for step in (9.989999, 9.99, 9.990001):
                            out.write((json.dumps(dict(poses=row(step))) + "\n").encode())
                    a, b = os.pipe()
                    search = Mock(population=None, workers=[Mock()])
                    search.workers[0].search.return_value = None
                    timer = Timings()
                    with (os.fdopen(a, "rb"), os.fdopen(b, "wb") as child.stdin,
                          os.fdopen(r, "rb") as child.stdout,
                          patch("solver.cutting.cooperate.strip.available", return_value=True),
                          patch("solver.cutting.cooperate.subprocess.Popen", return_value=child),
                          patch.object(Duet, "play", Duet.play),
                          patch.object(Duet, "accept", Duet.accept)):
                        timer._wrap(Duet, "play", "Duet.play")
                        timer._wrap(Duet, "accept", "Duet.accept", (3, "kind"))
                        p.duet.advance(search)
                        self.assertTrue(child.stdin.closed and child.stdout.closed)
                    child.wait.assert_called()
                    self.assertEqual(timer.report()["main"]["Duet.play"]["count"], 1)
                    self.assertEqual(p.stats["duet_failure"], 0)
                    self.assertGreaterEqual(p.stats["invalid"], 1)
                    self.assertAlmostEqual(p.lengths[MIX], 49.96)
                    self.assertTrue(replies)
                    for reply in replies:
                        self.check_reply(reply, SQUARES)
                    self.assertAlmostEqual(replies[-1]["candidates"][0]["score"]["length_mm"],
                                           4 * 49.96)


class AuditReports(unittest.TestCase):
    def test_pool_by_area_and_fabric_and_report_unreached_targets(self):
        a = dict(s=1, area_mm2=2, fabric_mm2=4, length_mm=2)
        b = dict(s=2, area_mm2=8, fabric_mm2=16, length_mm=4)
        better = dict(b, fabric_mm2=8, length_mm=2)
        streams = dict(first=[a], second=[b, better])
        self.assertAlmostEqual(pool([a, better])[0], 100 * 10/12)
        self.assertEqual(pooled_hit(streams, 80), 2)
        self.assertIsNone(pooled_hit(streams, 85))

    def test_deadline_inclusive_and_late_improvement_excluded(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "223" / "both" / "tiny"
            path.mkdir(parents=True)
            checkpoint = path / "5.json"
            checkpoint.write_bytes(b"fixture")
            point = dict(s=5, n=3, length_mm=40, area_mm2=200, fabric_mm2=400, u=50)
            late = dict(point, s=5.0001, length_mm=25, fabric_mm2=250, u=80)
            job = dict(seed=223, order="tiny", variant="both", cores="2,4", gpu=0, u=50,
                       first3=5, last=5.1, exit_s=5.2)
            checked = dict(valid=True, choices=3, verified=3, input_sha256="input",
                           sha256=digest(checkpoint), ready_s=5, elapsed_s=4.7, length_mm=40,
                           area_mm2=200, fabric_mm2=400, utilization_pct=50)
            trace = dict(seed=223, order="tiny", variant="both", cpu=[2, 4], budget_s=5,
                         profile_pair=True, profile_duet=True, profile_check=True,
                         rotation="free", device="cpu", input_sha256="input",
                         stats=dict(native_calls=1, wall_reserve_s=.25), startup_s=.1,
                         solver_start_s=0, solver_deadline_s=4.75, first3_wall_s=5,
                         last_write_s=5.1, events=[point, late], checkpoints={"5": point})

            def read(**changes):
                (path / "trace.json").write_text(json.dumps(dict(trace, **changes)))
                return inspect(Path(tmp), job, 5, checked, "input", 10)

            self.assertEqual(read(), [point])
            for change in (dict(checkpoints={"5": late}), dict(events=[late, point]),
                           dict(profile_duet=False), dict(cpu=[1, 3]), dict(solver_deadline_s=5)):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    read(**change)
            checkpoint.write_bytes(b"altered")
            with self.assertRaisesRegex(ValueError, "snapshot"):
                read()


if __name__ == "__main__":
    unittest.main()
