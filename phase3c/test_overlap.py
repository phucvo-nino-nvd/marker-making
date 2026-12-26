"""CPU-05 geometry and counter regressions. No solver or native binary needed."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import math
import unittest
from unittest.mock import patch

import shapely
from shapely import Polygon, box
from shapely.errors import GEOSException

from solver.cutting import checker


def diamond(t):
    return Polygon([(t - 10, t), (t, t + 10), (t + 10, t), (t, t - 10)])


def pair(depth, start=10):
    return [diamond(start), diamond(start + 10 - depth / math.sqrt(2))]


def outcome(shapes, stats):
    try:
        checker._check_overlap(shapes, [str(i) for i in range(len(shapes))], stats)
    except ValueError as exc:
        return str(exc)
    return None


class OverlapTests(unittest.TestCase):
    def compare(self, shapes, valid=None):
        expected = outcome(shapes, None)
        stats = Counter()
        self.assertEqual(outcome(shapes, stats), expected)
        if valid is not None:
            self.assertEqual(expected is None, valid)
        return stats

    def test_threshold_both_orders_and_large_coordinate_guard(self):
        for d in (-.01, 0., 1e-9, 1e-7, .009999, .01, .010001, .3):
            for shapes in (pair(d), [box(0, 0, 10, 10), box(10-d, 0, 20-d, 10)]):
                with self.subTest(depth=d):
                    self.compare(shapes, d <= .01)
                    self.compare(shapes[::-1], d <= .01)
            large = pair(d, start=1e9)
            for shapes in (large, large[::-1]):
                self.assertEqual(self.compare(shapes)["overlap_early"], 0)

    def test_clearance_avoids_triangulation_only_when_enabled(self):
        triangles = shapely.constrained_delaunay_triangles
        with patch.object(shapely, "constrained_delaunay_triangles", wraps=triangles) as spy:
            self.assertIsNone(outcome(pair(1e-9), None))
            self.assertEqual(spy.call_count, 2)
            spy.reset_mock()
            stats = Counter()
            self.assertIsNone(outcome(pair(1e-9), stats))
            self.assertEqual(stats["overlap_early"], 1)
            spy.assert_not_called()
            self.assertIsNotNone(outcome(pair(.010001), stats))
            self.assertEqual(stats["overlap_fallback"], 1)
            self.assertEqual(spy.call_count, 2)

    def test_early_numerical_failure_returns_to_original_path(self):
        stats = Counter()
        with patch.object(checker, "_shift_separates", side_effect=GEOSException("shift failed")):
            self.assertIsNone(outcome(pair(.005), stats))
            self.assertEqual(stats["overlap_fallback"], 1)
            self.assertEqual(stats["overlap_early"], 0)

    def test_containment_crossing_and_first_error_after_batch(self):
        with patch.object(checker, "_shift_separates", side_effect=AssertionError("too soon")):
            self.compare([box(0, 0, 10, 10), box(5, 5, 5.000001, 5.000001)], False)
        self.compare([box(0, 5, 10, 5.0001), box(5, 0, 5.0001, 10)], False)
        shapes = [diamond(i * (10 - 1e-9)) for i in range(131)]
        shapes[66] = shapes[65]
        shapes[130] = shapes[129]
        self.assertEqual(outcome(shapes, None), "65 chồng lên 66 quá 0,01 mm.")
        self.assertGreater(self.compare(shapes, False)["overlap_early"], 0)

    def test_shared_checker_retains_counts_only_even_on_invalid_input(self):
        inp = dict(W=40, order=dict(S=1), pieces=[
            dict(size="S", id="A", quantity=2, vertices=list(diamond(10).exterior.coords)[:-1])])
        layouts = [dict(markers=[dict(marker_id=1, spreads=[1])], placements=[
            dict(marker_id=1, set_id=1, size="S", piece_id="A", vertices=list(p.exterior.coords)[:-1])
            for p in pair(d)]) for d in (1e-9, .010001)]
        subject = checker.Checker(inp, cache=False)
        expected = [subject.check(layout) for layout in layouts]
        self.assertEqual([s["valid"] for s in expected], [True, False])
        self.assertIsNone(subject._overlap_reuse)
        stats = {}
        subject.enable_overlap_reuse(stats)
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(list(pool.map(subject.check, layouts * 8)), expected * 8)
        self.assertEqual(stats, dict(overlap_pairs=16, overlap_interiors=16,
                                     overlap_early=8, overlap_fallback=8))
        self.assertIsNone(subject._cache)
        self.assertIs(subject._overlap_reuse, stats)


if __name__ == "__main__":
    unittest.main()
