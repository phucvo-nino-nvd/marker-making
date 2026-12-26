"""CPU-04 regression tests against the independent, uncached checker."""
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from unittest.mock import patch

from solver.cutting import checker, master
from solver.cutting.planner import Layout, Planner
from solver.cutting.solver import Session, simple_marker


MIX = (1, 0, 0, 0)
ORDER = dict(W=10, order=dict(S=1), pieces=[
    dict(size="S", id="A", quantity=2, vertices=[[0, 0], [10, 0], [10, 10], [0, 10]])
])


def sample(session, offset=10, angle=0):
    return simple_marker(MIX, session.order, session.order.items(MIX),
                         [(0, 0, 0), (offset, 0, angle)])


class GeometryCache(unittest.TestCase):
    def test_order_opt_in_only(self):
        for flags in ({}, dict(profile_check=False), dict(profile_check=1),
                      dict(profile_check="true"), dict(profile_check=True, task="marker"),
                      dict(profile_check=True, initial={}, target_marker=1)):
            with self.subTest(flags=flags):
                session = Session(dict(input=ORDER, **flags))
                self.assertFalse(session.profile_check)
                self.assertEqual(session.checker._cache_capacity, 32)
                self.assertTrue(session.checker.check(sample(session))["valid"])
                self.assertFalse(session.stats)

    def test_three_plans_share_more_than_32_markers(self):
        session = Session(dict(input=ORDER, profile_check=True))
        self.assertEqual(session.checker._cache_capacity, 160)
        baseline = checker.Checker(ORDER)
        fresh = checker.Checker(ORDER, cache=False)
        layouts = [sample(session, i + 10) for i in range(36)]
        for result in layouts * 3:
            expected = fresh.check(result)
            self.assertTrue(expected["valid"])
            self.assertEqual(session.checker.check(result), expected)
            self.assertEqual(baseline.check(result), expected)
        self.assertEqual(len(baseline._cache), 32)
        self.assertEqual(session.stats["check_cache_misses"], 36)
        self.assertEqual(session.stats["check_cache_hits"], 72)
        self.assertEqual(session.stats["check_cache_evictions"], 0)

    def test_lru_entry_and_byte_budgets(self):
        session = Session(dict(input=ORDER, profile_check=True))
        a, b, c = [sample(session, i) for i in (10, 11, 12)]
        session.checker.check(a)
        size = session.checker._cache_bytes
        for capacity, budget in ((2, 32 << 20), (160, 2 * size)):
            stats = Counter()
            catalog = checker.Checker(ORDER, cache_capacity=capacity, cache_stats=stats)
            with patch.object(checker, "_CACHE_KEY_BUDGET", budget):
                for layout in [a, b, a, c, a, b]:
                    self.assertTrue(catalog.check(layout)["valid"])
                    self.assertLessEqual(catalog._cache_bytes, budget)
                    self.assertEqual(catalog._cache_bytes, sum(map(len, catalog._cache)))
            self.assertEqual(stats["check_cache_hits"], 2)
            self.assertEqual(stats["check_cache_evictions"], 2)
        with patch.object(checker, "_CACHE_KEY_LIMIT", 1):
            stats = Counter()
            catalog = checker.Checker(ORDER, cache_capacity=160, cache_stats=stats)
            self.assertTrue(catalog.check(a)["valid"])
            self.assertEqual(stats["check_cache_oversize"], 1)
            self.assertEqual(catalog._cache_bytes, 0)
        disabled = checker.Checker(ORDER, cache=False, cache_capacity=160, cache_stats=Counter())
        self.assertTrue(disabled.check(a)["valid"])
        self.assertIsNone(disabled._cache)
        self.assertFalse(disabled._cache_stats)

    def test_concurrent_miss_debits_same_key_once(self):
        session = Session(dict(input=ORDER, profile_check=True))
        layout = sample(session)
        barrier = Barrier(2, timeout=5)
        original = checker._check_overlap

        def race(*args):
            barrier.wait()
            return original(*args)

        with patch.object(checker, "_check_overlap", side_effect=race), ThreadPoolExecutor(2) as pool:
            scores = list(pool.map(session.checker.check, [layout, layout]))
        self.assertTrue(all(s["valid"] for s in scores))
        self.assertEqual(session.stats["check_cache_misses"], 2)
        self.assertEqual(len(session.checker._cache), 1)
        self.assertEqual(session.checker._cache_bytes, sum(map(len, session.checker._cache)))

    def test_geometry_never_caches_mutable_settings_or_scores(self):
        s = Session(dict(input=ORDER, profile_check=True))
        fresh = checker.Checker(ORDER, cache=False)
        layout = sample(s, angle=180)
        self.assertTrue(s.checker.check(layout)["valid"])
        for settings in (dict(rotation="fixed"), dict(rotation="set"),
                         dict(limits=dict(max_length_mm=19))):
            expected = fresh.check(layout, **settings)
            self.assertFalse(expected["valid"])
            self.assertEqual(s.checker.check(layout, **settings), expected)
        self.assertEqual(s.stats["check_cache_hits"], 3)
        mistyped = deepcopy(layout)
        mistyped["placements"][0]["vertices"][0][0] = False
        overproduced = deepcopy(layout)
        overproduced["markers"][0]["spreads"] = [2]
        for bad in (sample(s, 8), mistyped, overproduced):
            self.assertFalse(s.checker.check(bad)["valid"])
            self.assertEqual(s.checker.check(bad), fresh.check(bad))


class PlanFilter(unittest.TestCase):
    def test_worse_regular_plan_and_better_alternative_with_unchecked_length(self):
        s = Session(dict(input=ORDER, profile_check=True))
        p = Planner(s)
        p.items[MIX] = s.order.items(MIX)
        signature = ((MIX, 1),)
        self.assertTrue(p.update(MIX, [(0, 0, 0), (20, 0, 0)]))
        for x in (18, 16, 14):
            self.assertTrue(s.accept("incumbent", sample(s, x), (signature, ((1,),), x)))
        self.assertFalse(p.emit(signature, "longer"))
        self.assertEqual(s.trials, 3)
        self.assertEqual(s.stats["check_prefilter_skips"], 1)
        alt = Layout(MIX, [(0, 0, 0), (10, 0, 0)], sample(s)["placements"], 1000.)
        self.assertTrue(p.emit(signature, "shorter", alt=alt))
        self.assertEqual(s.trials, 4)
        self.assertEqual(s.accepted[0][2]["score"]["length_mm"], 20)

    def test_only_full_regular_plans_can_skip_audit(self):
        summaries = []
        for enabled in (False, True):
            inp = dict(ORDER, order=dict(S=5))
            s = Session(dict(input=inp, limits=dict(max_layers=3), profile_check=enabled))
            p = Planner(s)
            p.items[MIX] = s.order.items(MIX)
            signature = ((MIX, 5),)
            self.assertTrue(p.update(MIX, [(0, 0, 0), (20.1, 0, 0)]))
            self.assertTrue(p.emit(signature, "first"))
            self.assertFalse(p.emit(signature, "duplicate before 3"))
            self.assertTrue(p.emit(signature, "second", variant=1))
            self.assertTrue(p.emit(signature, "third", variant=2))
            self.assertEqual(s.trials, 4)
            self.assertFalse(p.emit(signature, "tie"))
            self.assertEqual(s.trials, 4 if enabled else 5)
            self.assertFalse(p.emit(signature, "different spread", variant=1))
            bad = Layout(MIX, [(0, 0, 0), (9, 0, 0)], sample(s, 9)["placements"], 0.)
            self.assertFalse(p.emit(signature, "overlap", alt=bad))
            self.assertTrue(s.failures)
            self.assertTrue(p.update(MIX, [(0, 0, 0), (20.099999, 0, 0)]))
            self.assertTrue(p.emit(signature, "improved"))
            self.assertEqual(s.stats["check_prefilter_skips"], int(enabled))
            self.assertEqual(s.accepted[0][2]["score"]["length_mm"], master.cost(signature, p.lengths))
            fresh = checker.Checker(inp, cache=False)
            for _, _, row in s.accepted:
                score = fresh.check(row["result"], limits=s.order.limits)
                self.assertEqual(score, dict(row["score"], elapsed_s=0.))
            summaries.append([(v, key, row["result"]) for v, key, row in s.accepted])
        self.assertEqual(*summaries)
