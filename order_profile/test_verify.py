"""Tiny offline fixtures, independent of the solver and the benchmark runs."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from order_profile import verify


def square(x):
    return [[x, 0], [x + 10, 0], [x + 10, 10], [x, 10]]


def response(width=20):
    candidates = []
    for x in range(3):
        piece = dict(marker_id=1, set_id=2, size="M", piece_id=1, vertices=square(x))
        result = dict(markers=[dict(marker_id=1, spreads=[1])], placements=[piece])
        fabric = width * (x + 10)
        score = dict(valid=True, elapsed_s=0.5, length_mm=x + 10, area_mm2=100,
                     fabric_mm2=fabric, utilization_pct=10000 / fabric)
        candidates.append(dict(result=result, score=score))
    return dict(task="order", rotation="free", best=0, candidates=candidates)


class TestVerifier(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        orders = Path(tmp.name) / "orders"
        orders.mkdir()
        for name, width in [("IN51", 20), (verify.DEV3, 40)]:
            piece = dict(id=1, size="M", vertices=square(0), quantity=1)
            order = dict(W=width, order={"M": 1}, pieces=[piece])
            (orders / f"{name}.json").write_text(json.dumps(order))
        mock = patch.object(verify, "ORDERS", orders)
        mock.start()
        self.addCleanup(mock.stop)
        self.run_dir = Path(tmp.name) / "run"

    def save(self, name, data, sample="IN51"):
        folder = self.run_dir / "b3" / sample
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.json").write_text(json.dumps(data))

    def test_cli_and_weighted_pool(self):
        self.save("trace", {})
        self.save(10, response())
        self.save(10, response(40), verify.DEV3)
        self.save(30, response())
        self.assertEqual(verify.main([str(self.run_dir), "--seconds", "10"]), 0)
        report = json.loads((self.run_dir / "verified.json").read_text())
        self.assertEqual(report["verified"], 6)
        summary, = report["summary"]
        self.assertAlmostEqual(summary["pooled"]["utilization_pct"], 100 / 3)
        self.assertEqual(summary["without_dev3"]["utilization_pct"], 50)
        report = verify.verify(self.run_dir, variants=["b3"], orders=["IN51"])
        self.assertEqual([r["seconds"] for r in report["rows"]], [10, 30])
        self.assertEqual(report["verified"], 6)

    def test_duplicate_changed_ids_invalid_geometry_and_bad_scores(self):
        bad = response()
        marker = bad["candidates"][1]["result"]["markers"][0]
        piece = bad["candidates"][1]["result"]["placements"][0]
        marker["marker_id"] = piece["marker_id"] = 42
        piece["set_id"] = 99
        piece["vertices"] = square(0)
        bad["candidates"][1]["score"] = bad["candidates"][0]["score"]
        bad["candidates"][2]["result"]["placements"][0]["vertices"][0][1] = -1
        self.save(10, bad)
        for second, field in enumerate(verify.METRICS, 11):
            bad = response()
            bad["candidates"][0]["score"][field] += 1
            self.save(second, bad)
        report = verify.verify(self.run_dir)
        self.assertFalse(report["valid"])
        first, *rest = report["rows"]
        self.assertEqual(first["verified"], 1)
        self.assertIn("duplicate layout", first["errors"][0])
        self.assertEqual(len(first["errors"]), 2)
        self.assertTrue(all(r["verified"] == 2 for r in rest))
        self.assertIsNone(report["summary"][0]["pooled"]["utilization_pct"])

    def test_missing_short_and_later_valid(self):
        short = response()
        short["candidates"].pop()
        self.save(10, short)
        self.save(30, response())
        args = [str(self.run_dir), "--seconds", "10", "15", "30"]
        self.assertEqual(verify.main(args), 1)
        report = json.loads((self.run_dir / "verified.json").read_text())
        self.assertEqual([r["verified"] for r in report["rows"]], [2, 0, 3])
        self.assertEqual([r["valid"] for r in report["rows"]], [False, False, True])

    def test_trace_per_checkpoint_even_when_identical_bytes(self):
        self.save(10, response())
        self.save(30, response())
        self.save(60, response())
        point = dict(n=3, s=0.6, u=50, area_mm2=100, fabric_mm2=200, length_mm=10)
        digest = hashlib.sha256((verify.ORDERS / "IN51.json").read_bytes()).hexdigest()
        self.save("trace", dict(variant="b3", order="IN51", rotation="free", input_sha256=digest,
                                checkpoints={10: dict(point, s=11), 30: point, 60: dict(point, u=49)}))
        report = verify.verify(self.run_dir, check_traces=True)
        self.assertEqual([r["valid"] for r in report["rows"]], [False, True, False])
        self.assertEqual(report["rows"][1]["ready_s"], 0.6)
