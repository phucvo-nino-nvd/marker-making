"""Cross-check periodic selection, reconstruction and fallback with original polygons."""

import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import orjson

from solver.cutting import periodic, strip
from solver.cutting.checker import check
from solver.cutting.periodic import Options
from solver.cutting.periodic.assembly import (
    layout,
    leftovers,
    result,
    sequence,
    split,
    verified_blocks,
)
from solver.cutting.periodic.pricing import Pool, native
from solver.cutting.periodic.selection import choose
from solver.cutting.periodic.squeeze import shorten
from solver.cutting.solver import Session


def sample(count=8):
    return {
        "W": 20,
        "order": {"S": count},
        "pieces": [
            {"size": "S", "id": 1, "quantity": 1, "vertices": [[-4, 2], [6, 2], [6, 12], [-4, 12]]}
        ],
    }


def starter(order):
    return result(order, [(0, 20 * i, 0, 0) for i in range(order.demand[0])])


PAIR = [(0, 0, 0, 0), (0, 0, 10, 180)]


class PeriodicTests(unittest.TestCase):
    def setUp(self):
        self.s = Session({"input": sample(), "seconds": 60})
        self.o = Pool(self.s.order, [], 223)

    @patch.object(strip, "available", return_value=True)
    def test_dispatch_preserves_limits_and_small_orders(self, available):
        req = {"input": sample(500), "seconds": 60}
        self.assertTrue(periodic.eligible(Session(req)))
        for option in (
            {"limits": {"max_layers": 1}},
            {"limits": {"max_sets": 3}},
            {"limits": {"max_length_mm": 9000}},
            {"device": "gpu"},
            {"rotation": "set"},
            {"rotation": "fixed"},
            {"task": "marker"},
            {"input": sample()},
            {"seconds": 59},
        ):
            self.assertFalse(periodic.eligible(Session(req | option)), option)
        with self.assertRaises(ValueError):
            Session(dict(req, rotation="fixed"), options=Options(seed_report={}))
        available.return_value = False
        self.assertFalse(periodic.eligible(Session(req)))

    @patch.object(strip, "available", return_value=True)
    def test_recheck_seeds_and_keep_valid_candidate_on_stop(self, _):
        plan = starter(self.s.order)
        bad = starter(self.s.order)
        bad["placements"].pop()
        report = {
            "best": 0,
            "limits": {"max_length_mm": 1},
            "candidates": [{"result": bad, "score": {"utilization_pct": 100}}, {"result": plan}],
        }
        reply = Session(self.s.req, options=Options(report), stop=lambda: True).run()
        self.assertEqual(reply["candidates"][0]["result"], plan)
        self.assertLess(reply["candidates"][0]["score"]["utilization_pct"], 50)
        with self.assertRaises(ValueError):
            Session(self.s.req, options=Options(bad)).run()

    @patch.object(strip, "available", return_value=True)
    def test_bad_periodic_geometry_never_replaces_seed(self, _):
        plan = starter(self.s.order)

        def insert(pool, *args):
            pool.add(PAIR, 10)

        def quick(pool, blocks, deadline, stop):
            return sequence(pool, blocks, time.monotonic() + 0.05, stop)

        session = Session(self.s.req, options=Options(plan))
        with (
            patch.object(Pool, "generate", insert),
            patch("solver.cutting.periodic.assembly.sequence", quick),
            patch("solver.cutting.periodic.assembly.layout", return_value=([(0, 0, 0, 0)] * 8, [])),
            patch("solver.cutting.periodic.selection.sequence", quick),
            patch("solver.cutting.periodic.squeeze.shorten", side_effect=lambda o, rows, *a: rows),
        ):
            reply = session.run()
        self.assertEqual(reply["candidates"][0]["result"], plan)
        self.assertTrue(session.failures)

    def test_exact_counts_with_both_seam_costs(self):
        key = self.o.add(PAIR, 10)
        self.o.add(PAIR, 15)
        self.o.add(PAIR * 5, 20)
        for uniform in (True, False):
            picked = choose(self.o, {}, time.monotonic() + 1, self.s.stop, uniform=uniform)
            self.assertEqual(picked, {key: 4})
            self.assertFalse(self.o.need.any())
            self.assertEqual(leftovers(self.o, 1, time.monotonic() + 1, self.s.stop), [])
            with patch.object(self.o, "prices", side_effect=AssertionError):
                self.o.generate(1, time.monotonic() + 1, self.s.stop)
        blocks = [(*self.o.columns[key], 4)]
        seq = sequence(self.o, blocks, time.monotonic() + 0.1, self.s.stop)
        rows, _ = layout(self.o, blocks, seq)
        score = check(sample(), result(self.s.order, rows))
        self.assertTrue(score["valid"], score)
        self.assertAlmostEqual(score["utilization_pct"], 100)

    def test_fractional_relaxation_and_expired_solver(self):
        key = self.o.add(PAIR, 10)
        with patch(
            "solver.cutting.periodic.selection.optimize",
            return_value=(np.array([0.5]), np.array([5.0])),
        ):
            picked = choose(self.o, {}, time.monotonic() - 1, self.s.stop)
        self.assertEqual(picked, {key: 4})
        self.assertEqual(choose(self.o, picked, time.monotonic() - 1, self.s.stop), picked)
        self.o.columns.clear()
        self.assertEqual(choose(self.o, {}, time.monotonic() + 1, self.s.stop), {})
        np.testing.assert_array_equal(self.o.need, self.o.full)

    def test_repair_returns_every_colliding_copy_to_residual(self):
        for poses, period in (
            ([(0, 0, 0, 0), (0, 0, 0, 0)], 10),
            ([(0, 0, 0, 0), (0, 12, 0, 0)], 20),
        ):
            self.o.columns.clear()
            key = self.o.add(poses, period)
            self.o.need[:] = 0
            blocks = verified_blocks(self.o, {key: 4})
            self.assertEqual(len(blocks[0][0]), 1)
            self.assertEqual(self.o.need.tolist(), [4])

    def test_balanced_residual_and_timeout(self):
        self.o.need = np.array([13, 7, 0, 4])
        self.o.flat = np.array([1.0, 2.0, 3.0, 4.0])
        batches = split(self.o, 3)
        np.testing.assert_array_equal(batches.sum(0), self.o.need)
        self.assertLessEqual(np.ptp(batches, axis=0).max(), 1)
        self.assertIsNone(leftovers(self.o, 2, time.monotonic() - 1, self.s.stop))
        rows = PAIR * 4
        self.assertIs(shorten(self.o, rows, [0, 10], 1, time.monotonic() - 1, self.s.stop), rows)

    def test_archive_identity_and_invalid_index(self):
        self.o.bands.add(self.o.add(PAIR, 10))
        with TemporaryDirectory() as temp:
            path = Path(temp) / "columns.jsonl"
            self.o.save(path)
            with self.assertRaises(FileExistsError):
                self.o.save(path)
            fresh = Pool(self.s.order, [], 42)
            fresh.load(path)
            self.assertEqual(fresh.bands, self.o.bands)
            other = Pool(Session({"input": sample(10)}).order, [], 42)
            with self.assertRaises(ValueError):
                other.load(path)
            path.write_bytes(orjson.dumps({"pieces": [[-1, 0, 0, 0]], "period": 10}))
            with self.assertRaises(ValueError):
                fresh.load(path)

    def test_worker_timeout_preserves_only_complete_lines(self):
        timeout = subprocess.TimeoutExpired("strip", 1, output=b'{"period":9}\n{"peri')
        with patch("subprocess.run", side_effect=timeout):
            self.assertEqual(
                native({"seconds": 1}, "--ring", time.monotonic() + 3), [{"period": 9}]
            )

    @unittest.skipUnless(strip.available(), "Build the release strip helper")
    def test_native_ring_with_real_checker(self):
        blocks = leftovers(self.o, 2, time.monotonic() + 1.5, self.s.stop)
        self.assertIsNotNone(blocks)
        seq = sequence(self.o, blocks, time.monotonic() + 0.15, self.s.stop)
        rows, _ = layout(self.o, blocks, seq)
        score = check(sample(), result(self.s.order, rows))
        self.assertTrue(score["valid"], score)


if __name__ == "__main__":
    unittest.main()
