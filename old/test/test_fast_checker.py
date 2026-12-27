"""Candidate parity and bench integration, without invoking nest or MILP."""

from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import warnings

import numpy as np
from shapely import box
from shapely.errors import GEOSException

import checker


def diamond(t):
    return [[t - 10, t], [t, t + 10], [t + 10, t], [t, t - 10]]


ORDER = dict(W=40, order=dict(S=1), pieces=[
    dict(size="S", id="A", quantity=2, vertices=diamond(10))])


def layout(depth):
    return dict(markers=[dict(marker_id=1, spreads=[1])], placements=[
        dict(marker_id=1, set_id=1, size="S", piece_id="A", vertices=diamond(t))
        for t in (10, 20 - depth / math.sqrt(2))])


class CandidateChecks(unittest.TestCase):
    def setUp(self):
        self.baseline = checker.Checker(ORDER, cache=False)
        self.candidate = checker.FastChecker(ORDER)

    def compare(self, result, valid, **options):
        expected = self.baseline.check(result, **options)
        self.assertEqual(expected["valid"], valid)
        self.assertEqual(self.candidate.check(result, **options), expected)

    def test_threshold_both_orders_and_malformed_vertices(self):
        for depth in (-.01, 0., 1e-9, 1e-7, .009999, .01, .010001, .3):
            with self.subTest(depth=depth):
                result = layout(depth)
                self.compare(result, depth <= .01, mix={"S": 1})
                result["placements"].reverse()
                self.compare(result, depth <= .01)
        result = layout(0)
        self.compare(result, True)
        result["placements"][0]["vertices"][0][0] = False
        self.compare(result, False)

    def test_early_certificate_and_fallback(self):
        with patch.object(checker, "_too_deep", wraps=checker._too_deep) as slow:
            self.assertTrue(self.candidate.check(layout(1e-9))["valid"])
            slow.assert_not_called()
            self.assertFalse(self.candidate.check(layout(.010001))["valid"])
            slow.assert_called_once()
        with patch.object(checker, "_shift_separates", side_effect=GEOSException("failure")) as shift:
            self.compare(layout(.005), True)
            shift.assert_called_once()
        with patch.object(checker, "_shift_separates", side_effect=AssertionError("too soon")):
            self.assertTrue(checker._fast_too_deep(box(0, 0, 10, 10), box(5, 5, 5.000001, 5.000001)))
        self.assertFalse(checker._shift_separates(box(0, 0, 1e9, 10), box(1e9, 0, 1e9 + 1, 10)))

    def test_lru_limits_and_settings_rechecked_on_hit(self):
        a, b, c = [layout(d) for d in (-1., -2., -3.)]
        self.compare(a, True)
        size = self.candidate._cache_bytes
        with patch.object(checker, "_fast_check_overlap", side_effect=AssertionError("expected hit")):
            self.compare(a, False, limits={"max_length_mm": 15})
            self.compare(a, True, elapsed_s=1.25)
        for capacity, budget in ((2, 32 << 20), (160, 2 * size)):
            self.candidate = checker.FastChecker(ORDER)
            with (patch.object(checker, "_CACHE_CAPACITY", capacity),
                  patch.object(checker, "_CACHE_KEY_BUDGET", budget),
                  patch.object(checker, "_fast_check_overlap", wraps=checker._fast_check_overlap) as checked):
                for result in (a, b, a, c, a, b):
                    self.compare(result, True)
                    self.assertLessEqual(self.candidate._cache_bytes, budget)
                    self.assertEqual(self.candidate._cache_bytes, sum(map(len, self.candidate._cache)))
                self.assertEqual(checked.call_count, 4)
        self.candidate = checker.FastChecker(ORDER)
        with patch.object(checker, "_CACHE_KEY_LIMIT", 1):
            self.compare(a, True)
            self.assertEqual(self.candidate._cache_bytes, 0)

    def test_two_concurrent_misses_charge_one_key(self):
        barrier = Barrier(2, timeout=5)
        overlap = checker._fast_check_overlap

        def race(*args):
            barrier.wait()
            return overlap(*args)

        result = layout(1e-9)
        with patch.object(checker, "_fast_check_overlap", side_effect=race), ThreadPoolExecutor(2) as pool:
            self.assertEqual(list(pool.map(self.candidate.check, [result] * 2)),
                             [self.baseline.check(result)] * 2)
        self.assertEqual(len(self.candidate._cache), 1)
        self.assertEqual(self.candidate._cache_bytes, sum(map(len, self.candidate._cache)))

    def test_archived_order(self):
        root = Path(__file__).resolve().parents[1]
        name = "dev3-105-pcs.json"
        inp = json.loads((root / "data/orders" / name).read_bytes())
        with gzip.open(root / "docs/orders" / (name + ".gz")) as f:
            result = json.load(f)["result"]
        expected = checker.Checker(inp, cache=False).check(result)
        self.assertTrue(expected["valid"])
        subject = checker.FastChecker(inp)
        self.assertEqual(subject.check(result), expected)
        self.assertEqual(subject.check(result), expected)

    def test_runner_requires_cold_final_validation_in_fast_mode(self):
        with patch.dict(os.environ), warnings.catch_warnings():
            import bench

        # Simulate an invalid candidate slipping through the lane pool.
        invalid = layout(.3)["placements"]
        group = {(1, 0, 0, 0): (30, invalid, "test.out")}
        with (TemporaryDirectory() as folder, patch.object(bench, "home", Path(folder)),
              patch.dict(os.environ),
              patch.object(bench, "ThreadPoolExecutor") as executor,
              patch.object(bench, "milp", return_value=SimpleNamespace(x=np.array([1]))),
              patch.object(bench, "Checker", wraps=checker.Checker) as cold,
              patch.object(checker, "FastChecker", wraps=checker.FastChecker) as candidates):
            path = Path(folder) / "order.json"
            bench.save(path, ORDER)
            executor.return_value.__enter__.return_value.map.return_value = [group]
            for flag in (None, "0", "true"):
                if flag is None:
                    os.environ.pop("IU_FAST_CHECK", None)
                else:
                    os.environ["IU_FAST_CHECK"] = flag
                with self.assertRaisesRegex(AssertionError, "chồng lên"):
                    bench.solve(path, range(16))
                candidates.assert_not_called()
                cold.assert_called_once_with(ORDER)
                cold.reset_mock()
            os.environ["IU_FAST_CHECK"] = "1"
            with self.assertRaisesRegex(AssertionError, "chồng lên"):
                bench.solve(path, range(16))
            candidates.assert_called_once_with(ORDER)
            cold.assert_called_once_with(ORDER, cache=False)
            self.assertFalse((Path(folder) / "order/result.json").exists())


if __name__ == "__main__":
    unittest.main()
