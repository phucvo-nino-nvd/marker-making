"""Checks for the shared benchmark and interactive order engine."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from checker import Checker
from solver.cutting.rustification import nest, order_search
from solver.cutting.rustification.periodic import Options
from solver.cutting.solver import Session, solve


def order():
    return {"W": 100, "order": {"S": 8, "M": 4}, "pieces": [
        {"size": size, "id": pid, "quantity": 1, "vertices": [[0, 0], [40, 0], [40, 25], [0, 25]]}
        for size, pid in [("S", 7), ("M", "7")]]}


class OrderSearchTests(unittest.TestCase):
    def test_route_preserves_specialised_modes(self):
        request = dict(input=order(), seconds=.2)
        self.assertTrue(order_search.supports(Session(request)))
        for options in (dict(task="marker"), dict(rotation="fixed"), dict(rotation="any"),
                        dict(rotation="set"), dict(limits={"max_layers": 4}),
                        dict(angles=[dict(size="S", piece_id=7, angle=180)]),
                        dict(initial={}, target_marker=1)):
            with self.subTest(options=options):
                self.assertFalse(order_search.supports(Session(request | options)))
        with patch("solver.cutting.strip.available", return_value=True):
            explicit = Session(request, options=Options(workers=4))
            self.assertFalse(order_search.supports(explicit))

    def test_mixed_marker_keeps_id_types_and_meets_demand(self):
        data = order()
        checker = Checker(data)
        self.assertEqual(len(nest.lanes(checker)), 16)
        pool = {}
        for mix in ({"S": 1, "M": 1}, {"S": 1}):
            lane = nest.Lane(data, checker, mix, 1)
            raw = [dict(piece_id=p["id"], set_id=1, vertices=[[x, y+i*25] for x,y in p["vertices"]])
                   for i, p in enumerate(lane.problem()["pieces"])]
            counts, rows = lane.convert(raw)
            self.assertTrue(nest.remember(pool, counts, 40, rows, "nest"))
            self.assertFalse(nest.remember(pool, counts, 41, rows, "nest"))
        result, sources = nest.combine(pool, (8, 4, 0, 0))
        self.assertEqual([s["layers"] for s in sources], [4, 4])
        self.assertTrue(checker.check(result)["valid"])
        self.assertIsNone(nest.combine(pool, (1, 4, 0, 0)))
        self.assertIsNone(nest.combine({}, (8, 4, 0, 0)))

    def test_missing_default_falls_back_but_wrong_gap_is_rejected(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, IU_NEST_BIN=""):
            path = Path(tmp) / "nest"
            with patch.object(nest, "order_binary", return_value=path):
                reply = solve(dict(input=order(), seconds=.1))
                self.assertEqual(reply["engine"], "cutting")
                self.assertIn("dự phòng", " ".join(reply["warnings"]))
                path.touch()
                with patch("perf.gap.subprocess.check_output", return_value="1"):
                    with self.assertRaisesRegex(ValueError, "Expected gap 0"):
                        solve(dict(input=order(), seconds=1))

    @patch.dict(os.environ, IU_ORDER_ENGINE="rust")
    def test_nonworking_binary_stops_after_one_pass(self):
        with patch.object(nest, "order_binary", return_value=Path(__file__).resolve()), \
             patch.object(order_search, "require_gap"), \
             patch.object(order_search, "_trial", side_effect=OSError("no output")) as attempt:
            result = solve(dict(input=order(), seconds=20))
            self.assertEqual(attempt.call_count, 16)
            self.assertEqual(result["nest_markers"], 0)
            self.assertTrue(all(c["nest_used"] == 0 for c in result["candidates"]))
            self.assertTrue(any("khởi tạo" in w for w in result["warnings"]))

    def test_checkpoints_must_pass_checker_before_use(self):
        bad = [dict(piece_id="0", set_id=1, vertices=[[0, 0], [1, 0], [1, 1], [0, 1]])]
        with patch.object(nest, "order_binary", return_value=Path(__file__).resolve()), \
             patch.object(order_search, "require_gap"), patch.object(order_search, "_trial", return_value=bad):
            response = solve(dict(input=order(), seconds=2))
            self.assertEqual(response["nest_markers"], 0)
            self.assertTrue(all(Checker(order()).check(c["result"])["valid"]
                                for c in response["candidates"]))


if __name__ == "__main__":
    unittest.main()
