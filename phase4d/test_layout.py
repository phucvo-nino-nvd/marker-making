"""Run with python -B -m unittest phase4d.test_layout. No compiled kernel needed."""
import os
from unittest import TestCase
from unittest.mock import Mock, patch

from phase4a.test_alns import MIX, seeded, workers
from solver.cutting.layout4d import Join, exchange
from solver.cutting.master import products
from solver.cutting.planner import Planner
from solver.cutting.solver import Session


DOUBLE = (2, 0, 0, 0)
VALID = [(0, 0, 0), (10, 0, 0), (20, 0, 0), (30, 0, 0)]


class LayoutTest(TestCase):
    def test_opt_in_only(self):
        req = dict(seeded().s.req, profile_pair=True, profile_overlap=True, search4="finish")
        with patch("solver.cutting.search4.Controller"):
            for flag in ("0", "true", "1"):
                with patch.dict(os.environ, IU_D_LAYOUT=flag):
                    p = Planner(Session(req))
                    self.assertEqual(isinstance(p.layout4d, Join), flag == "1")
                    self.assertEqual(p.stats["layout4d_enabled"], int(flag == "1"))

    def test_unequal_plies_odd_repeat_and_existing_column(self):
        b = (0, 1, 0, 0)
        ab = (1, 1, 0, 0)
        initial = ((MIX, 5), (b, 3), (ab, 1))
        mix, layers, plan = exchange(initial, MIX, b)
        self.assertEqual((mix, layers, dict(plan)), (ab, 3, {MIX: 2, ab: 4}))
        self.assertEqual(products(plan), products(initial))
        mix, layers, plan = exchange(initial, MIX, MIX)
        self.assertEqual((mix, layers, dict(plan)[MIX]), (DOUBLE, 2, 1))
        self.assertEqual(products(plan), products(initial))

    def test_early_cross_groups_by_size_and_preserves_set_angles(self):
        pieces = [dict(size=size, id="x", quantity=2,
                       vertices=[[0, 0], [10, 0], [10, 10], [0, 10]]) for size in ("S", "M")]
        req = dict(input=dict(W=10, order=dict(S=4, M=5), pieces=pieces),
                   rotation="set", seconds=45, profile_duet=True)
        p = Planner(Session(req))
        for unit in p.units:
            p.items[unit] = p.order.items(unit)
            self.assertTrue(p.update(unit, [(0, 0, 0), (30, 0, 0)]))
        p.refresh()
        p.alternatives()
        p.s.elapsed = Mock(return_value=16.)
        search = workers(VALID, None)
        self.assertTrue(Join(p).advance(search))
        self.assertEqual(p.stats["layout4d_cross"], 1)
        self.assertEqual(products(p.warm), p.target)
        self.assertEqual(p.stats["layout4d_saved_mm"], 160)
        # Lexicographic order selects M then S. S still comes first in Order.items.
        turned = search.workers[1].search.call_args.args[5]
        self.assertEqual([a for x, y, a in turned], [180, 180, 0, 0])
        self.assertGreater(turned[0][0], turned[2][0])

    def test_late_repeat_checks_runner_up_and_stops_after_one_attempt(self):
        p = seeded(rotation="fixed")
        p.s.left = Mock(return_value=1.4)
        join = Join(p)
        bad = [(0, 0, 0)] * 4
        search = workers(bad, VALID)
        self.assertTrue(join.advance(search))
        self.assertEqual(p.stats["layout4d_double"], 1)
        self.assertEqual(p.stats["layout4d_rejected"], 1)
        self.assertEqual(p.stats["layout4d_accepted"], 1)
        self.assertEqual(p.stats["layout4d_saved_mm"], 80)
        self.assertEqual(p.warm, ((DOUBLE, 2),))
        self.assertEqual(len(p.s.accepted), 3)
        self.assertTrue(all(p.s.check(row["result"], None)["valid"] for _, _, row in p.s.accepted))
        self.assertFalse(join.advance(search))
        for worker in search.workers:
            call = worker.search.call_args.args
            self.assertTrue(0 < call[4] <= .32 + 1e-6)
            self.assertTrue(all(a == 0 for x, y, a in call[5]))

    def test_bounds_reserve_and_triple(self):
        p = seeded()
        p.s.left = Mock(return_value=1.4)
        search = workers(VALID, VALID)
        p.order.max_sets = 1
        self.assertFalse(Join(p).advance(search))
        p.order.max_sets = 2
        p.order.max_length = 60
        self.assertFalse(Join(p).advance(search))
        p.order.max_length = 100
        p.s.left.return_value = .05
        self.assertFalse(Join(p).advance(search))
        p.s.left.return_value = 1.4
        p.s.accepted.pop()
        self.assertFalse(Join(p).advance(search))
        for worker in search.workers:
            worker.search.assert_not_called()
