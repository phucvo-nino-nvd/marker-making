"""A gap too small for a rigid insertion becomes usable by moving its neighbours."""
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock

from solver.cutting.compact4 import Compact
from solver.cutting.native import Native, native_available
from solver.cutting.planner import Planner
from solver.cutting.solver import Session


MIX = (1, 0, 0, 0)
ORDER = dict(W=10, order=dict(S=4), pieces=[
    dict(size="S", id=i, quantity=1, vertices=[[0, 0], [w, 0], [w, 5], [0, 5]])
    for i, w in enumerate((20, 30, 10, 20, 20), 1)
])
# First row spans 60, second row has gaps of 9, 2, 9 mm.
START = [(0, 0, 0), (20, 0, 0), (50, 0, 0), (9, 5, 0), (31, 5, 0)]
TIGHT = [(0, 0, 0), (20, 0, 0), (20, 5, 0), (0, 5, 0), (30, 5, 0)]


def seeded(rotation="fixed", initial=START):
    s = Session(dict(input=ORDER, rotation=rotation, seconds=20, profile_duet=True,
                     profile_check=True, profile_pair=True, profile_overlap=True))
    p = Planner(s)
    p.items[MIX] = p.order.items(MIX)
    assert p.update(MIX, list(initial))
    p.refresh()
    p.alternatives()
    assert len(s.accepted) == 3
    return p


class CompactTest(TestCase):
    def test_checked_savings_use_the_layer_count(self):
        p = seeded()
        worker = Mock()
        worker.search.return_value = TIGHT
        self.assertTrue(Compact(p).step(SimpleNamespace(workers=[worker]), .4))
        self.assertEqual(worker.search.call_args.args[2], 18)
        self.assertEqual(p.stats["compact4_layer_mm"], 40)
        self.assertEqual(p.s.accepted[0][2]["score"]["length_mm"], 200)
        self.assertEqual(p.best_unconstrained[MIX], (50, TIGHT))
        for _, _, row in p.s.accepted:
            self.assertTrue(p.s.check(row["result"], None)["valid"])

    def test_checker_rejects_shorter_but_overlapping_trial(self):
        p = seeded()
        worker = Mock()
        worker.search.return_value = TIGHT[:2] + [(19.95, 5, 0)] + TIGHT[3:]
        self.assertFalse(Compact(p).step(SimpleNamespace(workers=[worker]), .4))
        self.assertEqual(p.stats["compact4_rejected"], 1)
        self.assertEqual(p.stats["invalid"], 1)
        self.assertEqual(p.cols[MIX].poses, START)
        self.assertEqual(p.s.accepted[0][2]["score"]["length_mm"], 240)

    def test_skip_without_budget_triple_or_geometric_slack(self):
        p = seeded()
        search = SimpleNamespace(workers=[Mock()])
        compact = Compact(p)
        self.assertFalse(compact.step(search, .001))
        p.s.accepted.pop()
        self.assertFalse(compact.step(search, .4))
        self.assertFalse(Compact(seeded(initial=TIGHT)).step(search, .4))
        search.workers[0].search.assert_not_called()

    @skipUnless(native_available(), "Build the 4A native library first")
    def test_native_shifts_two_neighbours_and_preserves_direction(self):
        for rotation, angle in (("fixed", 0), ("set", 180), ("free", 0)):
            with self.subTest(rotation=rotation):
                p = seeded(rotation, [(x, y, angle) for x, y, _ in START])
                worker = Native(p.order)
                self.assertTrue(Compact(p).step(SimpleNamespace(workers=[worker]), .4))
                self.assertAlmostEqual(p.lengths[MIX], 50)
                poses = p.cols[MIX].poses
                self.assertEqual(poses[2][1], 5)
                self.assertTrue(all(poses[i][0] != START[i][0] for i in (3, 4)))
                if rotation != "free":
                    self.assertTrue(all(turn == angle for x, y, turn in poses))
                self.assertTrue(p.s.check(p.s.accepted[0][2]["result"], None)["valid"])
