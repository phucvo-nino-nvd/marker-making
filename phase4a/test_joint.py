"""Small integer oracles and controlled planner state. No native jobs."""
from collections import Counter
from itertools import combinations, product
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from solver.cutting import master, pricing
from solver.cutting.joint4 import Joint, pairs
from solver.cutting.solver import unit_mixes


S, M, L = (1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0)
A, B = (2, 1, 0, 0), (1, 2, 0, 0)


def fixture(anchor=False):
    target = (12, 12, 10 if anchor else 0, 0)
    session = SimpleNamespace(
        left=Mock(return_value=60.), elapsed=Mock(return_value=10.), duration=90.,
        stop=Mock(return_value=False), accepted=[(0, (), {"score": {"length_mm": 500.}})]*3)
    order = SimpleNamespace(ideal=lambda m: 10.*sum(m), counts=(18,)*4, max_length=100.)
    pool = SimpleNamespace(columns=[A, B], cap=3, features=pricing.Pricing.features)
    lengths = {S: 15., M: 15., (2, 0, 0, 0): 25.}
    if anchor:
        lengths[L] = 10.
    p = SimpleNamespace(s=session, target=target, order=order, pricing=pool, lengths=lengths,
                        units=unit_mixes(target), stats=Counter(), attempts=Counter(),
                        warm=master.complete_with_units(target, []), plan_set=set(), refresh=Mock())
    return p, Joint(p)


class IntegerPairs(TestCase):
    def test_brute_force_restricted_mixes(self):
        for target in ((2, 3, 4, 1), (5, 3, 0, 0), (0, 0, 4, 4), (6, 6, 0, 0)):
            mixes = unit_mixes(target) + list(pricing.vectors(target, 3))
            expected = set()
            for a, b in combinations(mixes, 2):
                h = master.max_layers(a, target)
                g = master.max_layers(b, target)
                for x, y in product(range(1, h+1), range(1, g+1)):
                    plan = tuple(sorted(((a, x), (b, y))))
                    if master.products(plan) == target:
                        expected.add(plan)
            actual = pairs(target, mixes, 3)
            self.assertEqual(tuple(sorted(expected)), actual)

    def test_interior_pair_is_missing_from_saturation_window(self):
        order = SimpleNamespace(demand=(36, 36, 0, 0))
        plan = tuple(sorted(((A, 12), (B, 12))))
        self.assertNotIn(plan, pricing.exact_pairs(order, 3, [A, B]))
        self.assertEqual(pairs(order.demand, [A, B], 3), (plan,))

    def test_multiple_of_primitive_residual_must_be_allowed(self):
        a, b = (0, 3, 0, 0), (2, 0, 0, 0)
        self.assertEqual(pairs((6, 9, 0, 0), [a, b], 3), (((a, 3), (b, 3)),))
        self.assertEqual(pairs((6, 9, 0, 0), [a], 3), ())
        self.assertIsNone(pairs((10**8, 9, 0, 0), [a, b], 3))


class JointPolicy(TestCase):
    def test_two_unknowns_are_measured_consecutively(self):
        for anchor in (False, True):
            p, policy = fixture(anchor)
            first = policy.select()
            self.assertIn(first, (A, B))
            self.assertNotIn(first, p.lengths)
            p.lengths[first] = 40.
            policy.after(first)
            self.assertFalse(p.plan_set)
            p.refresh.assert_not_called()
            second = policy.select()
            self.assertEqual({first, second}, {A, B})
            p.lengths[second] = 31.
            policy.after(second)
            self.assertEqual(len(p.plan_set), 1)
            plan, = p.plan_set
            self.assertEqual(master.products(plan), p.target)
            self.assertEqual(len(plan), 3 if anchor else 2)
            self.assertEqual(p.stats["joint_both_new"], 1)
            self.assertEqual(p.stats["joint_complete"], 1)
            self.assertEqual(p.stats["joint_saved_at_entry_mm"], 360 - 4*71)
            p.refresh.assert_called_once_with()
            self.assertIsNone(policy.select())

    def test_no_partner_after_failed_geometry(self):
        p, policy = fixture()
        first = policy.select()
        p.attempts[first] += 1
        policy.after(first)
        self.assertEqual(p.stats["joint_failed"], 1)
        self.assertIsNone(policy.select())
        self.assertFalse(p.plan_set)
        p.refresh.assert_not_called()

    def test_existing_column_counts_at_measured_cost(self):
        p, policy = fixture()
        p.lengths[A] = 31.
        self.assertEqual(policy.select(), B)
        p.lengths[B] = 90.
        policy.after(B)
        self.assertEqual(p.stats["joint_both_new"], 0)
        self.assertEqual(p.stats["joint_complete"], 1)
        self.assertEqual(p.stats["joint_better_at_entry"], 0)
        self.assertEqual(master.cost(next(iter(p.plan_set)), p.lengths), 484.)

    def test_unprofitable_or_out_of_bounds(self):
        p, policy = fixture()
        p.lengths[S] = p.lengths[M] = 10.
        self.assertIsNone(policy.select())
        p, policy = fixture()
        p.order.max_length = 31.
        self.assertIsNone(policy.select())

    def test_no_late_or_cancelled_measurement(self):
        p, policy = fixture()
        p.s.stop.return_value = True
        self.assertIsNone(policy.select())
        p.s.stop.return_value = False
        first = policy.select()
        p.lengths[first] = 33.
        policy.after(first)
        p.s.left.return_value = 1.
        self.assertIsNone(policy.select())
        self.assertEqual(p.stats["joint_calls"], 1)
        self.assertFalse(p.plan_set)
