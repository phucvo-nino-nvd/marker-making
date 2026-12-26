"""Controlled geometries for the JointRefine policy. No native jobs."""
from unittest import TestCase

from phase4a.test_joint import A, B, S, M, fixture
from solver.cutting import master
from solver.cutting.joint4 import Joint
from solver.cutting.joint_refine import JointRefine


def setup(unit=12.3):
    p, _ = fixture()
    p.lengths[S] = p.lengths[M] = unit
    p.s.accepted[0][2]["score"]["length_mm"] = master.cost(p.warm, p.lengths)
    return p, JointRefine(p)


def measure(policy, mix, length, adopt=()):
    p = policy.p
    p.attempts[mix] += 1
    p.lengths[mix] = length
    if adopt:
        p.warm = adopt
        p.s.accepted[0][2]["score"]["length_mm"] = master.cost(adopt, p.lengths)
    policy.after(mix)


class JointRefineTest(TestCase):
    def test_near_tie_reaches_compression_even_after_a_flat_restart(self):
        p, policy = setup()
        self.assertIsNone(Joint(p).select())
        first = policy.select()
        self.assertIn(first, (A, B))
        self.assertEqual(p.stats["joint_near"], 1)
        plan = policy.plan
        self.assertEqual(dict(plan)[first], 6)
        measure(policy, first, 37.5)
        self.assertEqual(policy.select(), first)
        measure(policy, first, 37.5)
        self.assertEqual(policy.select(), first)
        measure(policy, first, 36., adopt=plan)
        self.assertIsNone(policy.select())
        self.assertEqual(p.stats["joint_refine_calls"], 2)
        self.assertEqual(p.stats["joint_warm_plans"], 1)
        self.assertEqual(p.stats["joint_warm_columns"], 1)
        self.assertEqual(p.stats["joint_incumbent_hits"], 1)
        self.assertAlmostEqual(p.stats["joint_refine_marker_mm"], 9.)
        self.assertAlmostEqual(p.stats["joint_refine_incumbent_mm"], 5.4)
        self.assertAlmostEqual(p.stats["joint_incumbent_mm"], 5.4)

    def test_preserves_positive_pair_and_direct_gain(self):
        p, policy = setup(15.)
        a = policy.select()
        self.assertEqual(a, Joint(p).select())
        measure(policy, a, 40.)
        b = policy.select()
        self.assertEqual({a, b}, {A, B})
        measure(policy, b, 31., adopt=policy.plan)
        self.assertIsNone(policy.select())
        self.assertEqual(p.stats["joint_refine_calls"], 0)
        self.assertEqual(p.stats["joint_near"], 0)
        self.assertEqual(p.stats["joint_warm_columns"], 2)
        self.assertEqual(p.stats["joint_warm_plans"], 1)
        self.assertAlmostEqual(p.stats["joint_incumbent_mm"], 76.)

    def test_only_the_more_promising_side_is_revisited(self):
        p, policy = setup(15.)
        a = policy.select()
        measure(policy, a, 47.)
        b = policy.select()
        measure(policy, b, 44.)
        self.assertEqual(policy.select(), a)
        measure(policy, a, 46.8)
        self.assertAlmostEqual(p.stats["joint_refine_marker_mm"], .8)
        # A later master solve makes the pair obsolete. Do not credit it
        # to the preceding measurement or keep trying to beat a stale cost.
        p.warm = master.complete_with_units(p.target, [(a, 6)])
        p.lengths[a] = 40.
        p.s.accepted[0][2]["score"]["length_mm"] = master.cost(p.warm, p.lengths)
        self.assertIsNone(policy.select())
        self.assertEqual(p.stats["joint_warm_columns"], 1)
        self.assertEqual(p.stats["joint_warm_plans"], 0)
        self.assertEqual(p.stats["joint_incumbent_mm"], 0)

    def test_no_unpromising_or_late_retries(self):
        for reason in ("poor", "cancel", "late", "spent"):
            with self.subTest(reason=reason):
                p, policy = setup()
                m = policy.select()
                measure(policy, m, 60. if reason == "poor" else 37.5)
                if reason == "cancel":
                    p.s.stop.return_value = True
                if reason == "late":
                    p.s.left.return_value = 1.
                if reason == "spent":
                    p.stats["joint_refine_s"] = 3.
                self.assertIsNone(policy.select())
                self.assertEqual(p.stats["joint_refine_calls"], 0)

    def test_near_tie_only_at_the_start_and_never_for_a_large_deficit(self):
        p, policy = setup()
        policy.bursts = 2
        self.assertIsNone(policy.select())
        p, policy = setup(10.)
        self.assertIsNone(policy.select())
        self.assertEqual(p.stats["joint_near"], 0)
