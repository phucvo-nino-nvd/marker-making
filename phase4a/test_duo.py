"""Duo uses the same marker and wall deadline for both native workers."""
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from phase4a.test_alns import MIX, seeded, workers
from solver.cutting.compact4 import Compact
from solver.cutting.duo4 import Duo
from solver.cutting.explore import Portfolio
from solver.cutting.native import native_available


def proposal(x):
    return [(0., 0., 0), (x, 0., 0)]


class DuoTest(TestCase):
    def test_two_styles_shared_marker_separate_seed_streams_and_checked_fallback(self):
        p = seeded()
        current = p.cols[MIX].poses
        duo = Duo(p)
        search = workers(proposal(3), proposal(12))
        self.assertTrue(duo.step(search, .48))
        compact, repair = [w.search.call_args.args for w in search.workers]
        self.assertEqual(compact[2:4], (18, 9))
        self.assertEqual(repair[2], 17)
        self.assertIn(repair[3], range(1, 7))
        self.assertEqual(compact[1], Compact(p).rng.getrandbits(63))
        self.assertTrue(2**63 <= repair[1] < 2**64)
        for call in (compact, repair):
            self.assertIs(call[0], p.items[MIX])
            self.assertIs(call[5], current)
            self.assertTrue(0 < call[4] < .48)
        self.assertEqual(p.stats["duo_both"], 1)
        self.assertEqual(p.stats["duo_compact_rejected"], 1)
        self.assertEqual(p.stats["duo_fallback"], 1)
        self.assertEqual(p.stats["duo_won_alns"], 1)
        self.assertEqual(p.stats["duo_alns_saved_mm"], 72)
        self.assertEqual(p.stats["duo_layer_mm"], 72)
        self.assertEqual(p.lengths[MIX], 22)
        self.assertEqual(p.best_unconstrained[MIX], (22, proposal(12)))
        self.assertGreater(duo.repair.weights[repair[3]-1], 1.)
        self.assertFalse(any(k.startswith(("compact4_", "alns_")) for k in p.stats))
        self.assertTrue(all(p.s.check(row["result"], None)["valid"]
                            for _, _, row in p.s.accepted))

    def test_shortest_valid_checked_once_regardless_of_worker_order(self):
        for poses, winner in (((proposal(12), proposal(10)), "alns"),
                              ((proposal(10), proposal(12)), "compact")):
            with self.subTest(winner=winner):
                p = seeded()
                p.update = Mock(wraps=p.update)
                self.assertTrue(Duo(p).step(workers(*poses), .48))
                p.update.assert_called_once_with(MIX, proposal(10))
                self.assertEqual(p.stats["duo_won_" + winner], 1)
                self.assertEqual(p.stats["duo_saved_mm"], 80)

    def test_alternate_exact_ties_and_count_submillimetre_marker_savings(self):
        p = seeded()
        duo = Duo(p)
        for x in (29.995, 29.990):
            self.assertTrue(duo.step(workers(proposal(x), proposal(x)), .48))
        self.assertEqual(p.stats["duo_ties"], 2)
        self.assertEqual(p.stats["duo_tiny"], 2)
        self.assertEqual(p.stats["duo_won_compact"], 1)
        self.assertEqual(p.stats["duo_won_alns"], 1)
        self.assertAlmostEqual(p.stats["duo_layer_mm"], .04)

    def test_never_start_without_two_workers_budget_or_triple(self):
        p = seeded()
        duo = Duo(p)
        search = workers(None, None)
        self.assertFalse(duo.step(workers(None), .48))
        self.assertFalse(duo.step(search, .001))
        p.s.accepted.pop()
        self.assertFalse(duo.step(search, .48))
        for w in search.workers:
            w.search.assert_not_called()

    def test_attempt_limit_and_oversize_are_distinct(self):
        p = seeded()
        duo = Duo(p)
        search = workers(None, None)
        for _ in range(4):
            self.assertFalse(duo.step(search, .48))
        self.assertEqual(p.stats["duo_calls"], 3)
        self.assertEqual(p.stats["duo_exhausted"], 1)
        self.assertEqual(len(duo.repair.tried), 3)
        p.items[MIX] *= 129
        self.assertFalse(duo.step(search, .48))
        self.assertEqual(p.stats["duo_skipped"], 1)
        for w in search.workers:
            self.assertEqual(w.search.call_count, 3)

    def test_worker_is_joined_when_primary_raises(self):
        p = seeded()
        search = workers(None, None)
        search.pool = Mock()
        search.workers[0].search.side_effect = RuntimeError("worker error")
        with self.assertRaisesRegex(RuntimeError, "worker error"):
            Duo(p).step(search, .48)
        search.pool.submit.return_value.result.assert_called_once_with()

    def test_expensive_rejection_leaves_no_time_for_another_check(self):
        p = seeded()
        search = workers(proposal(3), proposal(12))
        with patch("solver.cutting.duo4.time") as clock:
            clock.monotonic.return_value = 0.

            def costly_rejection(mix, poses):
                clock.monotonic.return_value = .475
                return False

            p.update = Mock(side_effect=costly_rejection)
            self.assertFalse(Duo(p).step(search, .48))
            p.update.assert_called_once_with(MIX, proposal(3))
        self.assertEqual(p.stats["duo_clipped"], 1)
        self.assertEqual(p.stats["duo_fallback"], 0)

    @skipUnless(native_available(), "Build the 4A native library first")
    def test_native_uses_existing_portfolio_and_publishes_valid_plan(self):
        p = seeded("fixed")
        with Portfolio(p.s) as search:
            self.assertNotEqual(search.workers[0].ptr, search.workers[1].ptr)
            self.assertTrue(Duo(p).step(search, .48))
            for w in search.workers:
                self.assertEqual(w.stats["calls"], 1)
        self.assertEqual(p.stats["duo_compact_trials"], 1)
        self.assertEqual(p.stats["duo_alns_trials"], 1)
        self.assertEqual(p.lengths[MIX], 20)
        self.assertEqual(p.s.accepted[0][2]["score"]["length_mm"], 80)
        self.assertTrue(p.s.check(p.s.accepted[0][2]["result"], None)["valid"])
