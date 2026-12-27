import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from solver.cutting import portfolio
from solver.cutting.solver import Session


def order():
    return dict(W=100, order={"S": 1}, pieces=[
        dict(id="front", size="S", quantity=1, vertices=[[0, 0], [40, 0], [40, 25], [0, 25]])])


def plan(offset):
    return dict(markers=[dict(marker_id=1, spreads=[1])], placements=[
        dict(piece_id="front", size="S", marker_id=1, set_id=1,
             vertices=[[x + offset, y] for x, y in order()["pieces"][0]["vertices"]])])


class PortfolioTests(unittest.TestCase):
    def test_distinct_cores_and_cap(self):
        def topology(path):
            return str(int(path.parts[-3][3:]) % 96)
        with patch.object(Path, "read_text", topology), patch("os.sched_getaffinity") as mask:
            for count, expected in [(31, 0), (32, 1), (63, 1), (64, 2), (96, 2)]:
                mask.return_value = {*range(count), *range(96, 96 + count)}
                self.assertEqual(portfolio.slots(), [list(range(i*32, i*32+32)) for i in range(expected)])

    def run_pair(self, outputs):
        def launch(name, cores, folder, session):
            self.assertEqual(len(cores), 16)
            if name in outputs:
                (folder / (name + ".json")).write_text(json.dumps(outputs[name]))
            return Mock(poll=Mock(return_value=0 if name in outputs else 1))
        session = Session(dict(input=order(), seconds=10))
        with TemporaryDirectory() as tmp, patch.object(portfolio, "launch", launch):
            return portfolio.race(session, list(range(32)), Path(tmp))

    def test_both_winners(self):
        for winner, loser in (("b911", "rustification"), ("rustification", "b911")):
            result = self.run_pair({winner: plan(0), loser: plan(15)})
            self.assertEqual(result["portfolio"]["winner"], winner)
            self.assertEqual(result["candidates"][0]["result"], plan(0))

    def test_invalid_or_failed_worker(self):
        for outputs in ({"b911": plan(0)}, {"b911": plan(0), "rustification": plan(-20)}):
            result = self.run_pair(outputs)
            self.assertEqual(result["portfolio"]["winner"], "b911")
            self.assertIn("rustification", result["portfolio"]["errors"])
        with self.assertRaises(RuntimeError):
            self.run_pair({})

    def test_late_result_rejected(self):
        session = Session(dict(input=order(), seconds=10))
        session.engine = "portfolio"
        session.deadline = 0
        self.assertFalse(session.accept("late", plan(0), "b911"))
        self.assertFalse(session.accepted)
