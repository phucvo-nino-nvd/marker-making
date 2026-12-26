"""Differential tests for the call-local polygon cache, using real GEOS."""
import math
import unittest
from unittest.mock import patch

import numpy as np
import shapely
from shapely import Polygon, box

from solver.cutting import checker
from phase3b import geometry


def diamond(t):
    return Polygon([(t-10, t), (t, t+10), (t+10, t), (t, t-10)])


def outcome(fn, *args):
    try:
        return fn(*args)
    except Exception as error:
        return type(error), str(error)


class OverlapTests(unittest.TestCase):
    def compare(self, polygons, valid=None):
        labels = [f"piece {i}" for i in range(len(polygons))]
        expected = outcome(checker._check_overlap, polygons, labels)
        self.assertEqual(outcome(geometry.check_overlap, polygons, labels), expected)
        if valid is not None:
            self.assertIs(expected is None, valid)
        return expected

    def test_reused_triangles_and_right_tree_are_call_local(self):
        step = 10 - .005 / math.sqrt(2)
        polygons = [diamond(-step), diamond(step), diamond(0)]
        self.compare(polygons, True)
        with patch.object(geometry, "shapely", wraps=shapely) as spy:
            for n in range(1, 3):
                geometry.check_overlap(polygons, ["left", "right", "center"])
                self.assertEqual(spy.constrained_delaunay_triangles.call_count, 3*n)
                self.assertEqual(spy.get_parts.call_count, 3*n)
                self.assertEqual(spy.STRtree.call_count, 2*n)  # Outer + center.
        polygons[2] = diamond(.012)
        self.compare(polygons, False)

    def test_batches_and_first_error_order(self):
        self.compare([], True)
        self.compare([diamond(0)], True)
        chain = np.array([diamond(i * 9.997) for i in range(131)], dtype=object)
        self.compare(chain, True)
        chain[66] = chain[65]
        chain[130] = chain[129]
        error = self.compare(chain, False)
        self.assertEqual(error, (ValueError, "piece 65 chồng lên piece 66 quá 0,01 mm."))
        self.compare([diamond(0)] * 130, False)

    def test_horizontal_vertical_and_diagonal_thresholds(self):
        for depth in (-1., 0., .0099, .01, .0101, .2):
            with self.subTest(depth=depth):
                square = box(0, 0, 10, 10)
                self.compare([square, box(10-depth, 0, 20-depth, 10)], depth <= .01)
                self.compare([square, box(0, 10-depth, 10, 20-depth)], depth <= .01)
                self.compare([diamond(0), diamond(10-depth/math.sqrt(2))], depth <= .01)
                # At large coordinates ulp can exceed the shift guard. Use the
                # reference's floating-point decision in both pair directions.
                for base in (1e8, 1e11):
                    pair = [diamond(base), diamond(base+10-depth/math.sqrt(2))]
                    self.compare(pair)
                    self.compare(pair[::-1])

    def test_concavity_containment_and_thin_crossing(self):
        corner = Polygon([(0, 0), (10, 0), (10, 2), (2, 2), (2, 10), (0, 10)])
        for d in (0., .007, .0071, 1.):
            inset = box(2-d, 2-d, 10-d, 10-d)
            self.compare([corner, inset], math.hypot(d, d) <= .01)
            self.compare([inset, corner], math.hypot(d, d) <= .01)
        self.compare([corner, box(1, 1, 1.001, 1.001)], False)
        self.compare([box(0, 5, 10, 5.001), box(5, 0, 5.001, 10)], False)

    def test_near_parallel_contact_both_directions(self):
        # Same reduced case as test_cutting_checker.ReportTests. A positive
        # DE-9IM hit can disagree with the rounded Minkowski obstacle.
        left = Polygon([
            [8914.504884220905,573.0626368582591], [8911.755884220906,555.4076368582591],
            [8905.057884220905,512.3646368582592], [8956.754884220905,553.9826368582592],
            [8956.754884220905,1454.0616368582591], [8955.875884220904,1459.7156368582591],
            [8955.128884220905,1464.5036368582591], [8911.011884220905,1457.4246368582592],
            [8914.504884220905,1434.9816368582592]])
        right = Polygon([
            [8873.638308076119,601.7256368582591], [8859.83630807612,512.364636858259],
            [8903.95630807612,505.2856368582591], [8910.654308076118,548.3286368582592],
            [8911.53330807612,553.9826368582592], [8913.415308076119,566.0696368582592],
            [8913.415308076119,1441.9736368582592], [8911.53330807612,1454.0616368582591],
            [8910.654308076118,1459.7156368582591]])
        for pair in ([left, right], [right, left]):
            self.compare(pair, True)
            self.compare([Polygon(shapely.get_coordinates(p) + (.05, 0))
                          if p is right else p for p in pair], False)

    def test_no_triangle_witness_keeps_same_error(self):
        a = Polygon([(0, 0), (10, 0), (0, 10)])
        b = Polygon([(2, 10), (10, 2), (10, 10)])
        self.compare([a, b], True)
        # Force the defensive error branch below the DE-9IM filter.
        expected = outcome(checker._too_deep, a, b)
        self.assertEqual(expected, (ValueError, "Không thể xác nhận độ chồng lấn."))
        self.assertEqual(outcome(geometry._too_deep, geometry._Piece(a), geometry._Piece(b)), expected)
