"""ALNS controller tests use the real checker. Native tests need the 4A build."""
from concurrent.futures import Future
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock

from solver.cutting.alns import ALNS
from solver.cutting.explore import Portfolio
from solver.cutting.native import LIB, Native, library, native_available
from solver.cutting.planner import Planner
from solver.cutting.solver import Session


MIX = (1, 0, 0, 0)
ORDER = dict(W=10, order=dict(S=4), pieces=[
    dict(size="S", id="a", quantity=2, vertices=[[0, 0], [10, 0], [10, 10], [0, 10]])
])


def seeded(rotation="free"):
    s = Session(dict(input=ORDER, profile_duet=True, profile_check=True, seconds=30,
                     rotation=rotation))
    p = Planner(s)
    p.items[MIX] = p.order.items(MIX)
    assert p.update(MIX, [(0, 0, 0), (30, 0, 0)])
    p.refresh()
    p.alternatives()
    assert len(s.accepted) == 3
    return p


class Inline:
    def submit(self, fn, *args):
        ready = Future()
        ready.set_result(fn(*args))
        return ready


def workers(*responses):
    return SimpleNamespace(
        pool=Inline(),
        workers=[SimpleNamespace(search=Mock(return_value=poses)) for poses in responses],
        length=lambda items, poses: max(x+10 for x, y, a in poses),
    )


class ALNSTest(TestCase):
    def test_malformed_geometry_loses_to_checked_runner_up(self):
        p = seeded()
        search = workers([(0, 0, 0), (3, 0, 0)], [(0, 0, 0), (12, 0, 0)])
        op = ALNS(p)
        self.assertTrue(op.step(search, .5))
        self.assertEqual(p.stats["alns_rejected"], 1)
        self.assertEqual(p.stats["alns_improved"], 1)
        self.assertEqual(p.stats["alns_saved_mm"], 4*(40-22))
        self.assertEqual(p.stats["alns_saved_mm_at_entry_layers"], 4*(40-22))
        self.assertEqual(p.lengths[MIX], 22)
        self.assertEqual(p.best_unconstrained[MIX][1], p.cols[MIX].poses)
        self.assertEqual(len(p.s.accepted), 3)
        self.assertTrue(all(row["score"]["valid"] for _, _, row in p.s.accepted))
        self.assertGreater(max(op.weights), min(op.weights))
        codes = [worker.search.call_args.args[3] for worker in search.workers]
        self.assertEqual(len(set(codes)), 2)
        self.assertTrue(all(1 <= code <= 6 for code in codes))

    def test_no_gain_keeps_published_solutions_and_explores_all_pairs(self):
        p = seeded()
        op, search = ALNS(p), workers(None, p.cols[MIX].poses)
        original = p.s.accepted
        for _ in range(3):
            self.assertFalse(op.step(search, .5))
        self.assertIs(p.s.accepted, original)
        self.assertEqual(p.stats["alns_trials"], 6)
        self.assertEqual(sorted(op.tried), list(range(6)))
        self.assertTrue(all(0 < score < 1 for score in op.weights))

    def test_near_deadline_missing_triple_and_stop_skip_native(self):
        p = seeded()
        op, search = ALNS(p), workers(None, None)
        self.assertFalse(op.step(search, .003))
        p.s.left = Mock(return_value=.05)
        self.assertFalse(op.step(search, .5))
        p.s.left.return_value = 8.
        p.s.stop = Mock(return_value=True)
        self.assertFalse(op.step(search, .5))
        p.s.stop.return_value = False
        p.s.accepted.pop()
        self.assertFalse(op.step(search, .5))
        for worker in search.workers:
            worker.search.assert_not_called()

    def test_adaptation_rewards_only_the_checked_winner(self):
        op = ALNS(seeded())
        for _ in range(50):
            op._record((1, 4), 4, .01)
        self.assertGreater(op.weights[4], 1)
        self.assertGreater(op.weights[1], 0)
        self.assertEqual(op.weights[2], 1)

    @skipUnless(native_available(), "4A native library required")
    def test_half_turn_interlocks_triangles_with_overlapping_boxes(self):
        order = dict(W=10, order=dict(S=4), pieces=[
            dict(size="S", id="t", quantity=2, vertices=[[0, 0], [20, 0], [0, 10]])
        ])
        p = Planner(Session(dict(input=order, seconds=30, rotation="free")))
        p.items[MIX] = p.order.items(MIX)
        initial = [(0, 0, 0), (20, 0, 0)]
        self.assertTrue(p.update(MIX, initial))
        trial = Native(p.order).search(p.items[MIX], 223, 17, 1, .05, initial)
        self.assertIsNotNone(trial)
        self.assertEqual({a for x, y, a in trial}, {0, 180})
        self.assertTrue(p.update(MIX, trial))
        self.assertAlmostEqual(p.lengths[MIX], 20.)

    @skipUnless(native_available(), "4A native library required")
    def test_native_operators_and_rotations(self):
        self.assertEqual(library(LIB).iu_search4_version(), 1)
        for rotation in ("fixed", "set", "free"):
            p = seeded(rotation)
            worker = Native(p.order)
            poses, items = p.cols[MIX].poses, p.items[MIX]
            for code in range(1, 7):
                with self.subTest(rotation=rotation, code=code):
                    trial = worker.search(items, 223, 17, code, .05, poses)
                    self.assertIsNotNone(trial)
                    self.assertAlmostEqual(max(x+10 for x, y, a in trial), 20.)
                    if rotation == "fixed":
                        self.assertTrue(all(a == 0 for x, y, a in trial))
                    if rotation == "set":
                        self.assertEqual(len({a for x, y, a in trial}), 1)
            with Portfolio(p.s) as search:
                op = ALNS(p)
                self.assertTrue(op.step(search, .3))
                self.assertEqual(p.stats["alns_saved_mm"], 80)
                self.assertFalse(op.step(search, .3))
                self.assertEqual(p.stats["alns_calls"], 1)
