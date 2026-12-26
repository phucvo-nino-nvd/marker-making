"""Checks for the experimental protocol, independent of the CPU kernels."""
from collections import Counter
import unittest
from unittest.mock import patch

from phase3b.trial import lane_shift
from phase3c import flags, MODES
from phase3c.compare import delta
from phase3c.test_schedule import seeded


class Measurements(unittest.TestCase):
    def test_cohorts_rotate_over_physical_cores(self):
        for arms in (2, 4):
            width = 4 // arms
            allocation = [Counter() for _ in range(arms)]
            tasks = [(i, n) for i in range(3)
                     for n in range(11)[::1 if i % 2 == 0 else -1]]
            for pos, (i, n) in enumerate(tasks):
                wave, cohort = divmod(pos, width)
                shift = lane_shift(wave, cohort, width, arms, i, n)
                for a in range(arms):
                    allocation[a][cohort * arms + (a + shift) % arms] += 1
            for counts in allocation:
                self.assertEqual(set(counts), set(range(4)))
                self.assertLessEqual(max(counts.values()) - min(counts.values()), 1)

    def test_full_factorial_flags(self):
        self.assertEqual([(flags(m)["profile_overlap"], flags(m)["profile_schedule"])
                          for m in MODES], [(False, False), (True, False),
                                            (False, True), (True, True)])
        with self.assertRaises(ValueError):
            flags("unlisted")

    def test_pooled_delta_reweights_after_exclusion(self):
        rows = {(1, tag, name): {"check": {"area_mm2": 50, "fabric_mm2": fabric}}
                for tag, values in (("a", (100, 200)), ("b", (200, 100)))
                for name, fabric in enumerate(values)}
        self.assertAlmostEqual(delta(rows, "a", "b", [0, 1], [1]), 0)
        self.assertAlmostEqual(delta(rows, "a", "b", [0], [1]), -25)

    def test_aborted_refresh_is_not_counted_as_solved(self):
        p = seeded()
        p.schedule.solved = p.stats["improved"] - 1
        p.touched.clear()
        with patch.object(p, "refresh") as refresh:
            p._finish()
        refresh.assert_called_once_with(integer=True)
        self.assertEqual(p.stats["sched_final_pending"], 1)
        self.assertEqual(p.stats["sched_final_refresh"], 0)

    def test_late_row_search_leaves_time_for_publication(self):
        p = seeded()
        p.s.elapsed = lambda: 28.1
        p.s.left = lambda: 1.35
        p.duet.next_row = 0
        with patch("solver.cutting.cooperate.offer_rows") as offer:
            p.duet.advance(type("Search", (), {"workers": [object()]})())
        offer.assert_not_called()
        self.assertEqual(p.stats["sched_row_deferred"], 1)
