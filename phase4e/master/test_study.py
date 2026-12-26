"""Restricted-master examples. No search or native geometry build needed."""
import math
from fractions import Fraction
from unittest import TestCase

from solver.cutting import master
from phase4e.master.study import dual_bound, optimize, summarize


ONE, TWO = (1, 0, 0, 0), (2, 0, 0, 0)


class StudyTest(TestCase):
    def test_fractional_vs_integer(self):
        costs = {ONE: 5., TWO: 8.}
        demand = (3, 0, 0, 0)
        plan, info = optimize(demand, costs, ((ONE, 3),), 2.)
        self.assertTrue(info["optimal"])
        self.assertEqual(master.products(plan), demand)
        self.assertEqual(master.cost(plan, costs), 13.)
        self.assertAlmostEqual(info["lp_lower_mm"], 12.)
        self.assertEqual(Fraction(info["dual_prices"][0]), 4)

    def test_dual_repaired_before_reporting(self):
        costs = {ONE: 5., TWO: 8.}
        raw = [math.nextafter(4., math.inf), 0., 0., 0.]
        lower, prices = dual_bound((3, 0, 0, 0), costs, raw)
        self.assertLessEqual(lower, 12.)
        for mix, length in costs.items():
            self.assertLessEqual(sum(n * Fraction(p) for n, p in zip(mix, prices)), Fraction(length))

    def test_weighted_pool(self):
        def row(w, length):
            return dict(area_mm2=50., width=w, snapshots={"run": {"length_mm": length}},
                        solver={"optimal": True},
                        length_mm=dict(best=length, fixed=length, integer=length, lp_bound=length))
        result = summarize([row(2, 100), row(3, 50)])
        self.assertAlmostEqual(result["stages"]["best"]["u"], 10000 / 350)
        self.assertEqual(result["remix_pp"], 0.)
        self.assertEqual(result["optimal"], 2)
