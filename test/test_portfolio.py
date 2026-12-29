import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import Mock, patch

from checker import Checker
from solver.cutting import native, order_worker, portfolio, strip
from solver.cutting.model import Order
from solver.cutting.solver import Session


def order():
    return dict(W=100, order={"S": 1}, pieces=[
        dict(id="front", size="S", quantity=1, vertices=[[0, 0], [40, 0], [40, 25], [0, 25]])])


def plan(offset):
    return dict(markers=[dict(marker_id=1, spreads=[1])], placements=[
        dict(piece_id="front", size="S", marker_id=1, set_id=1,
             vertices=[[x + offset, y] for x, y in order()["pieces"][0]["vertices"]])])


class PortfolioTests(unittest.TestCase):
    def test_geometry_and_population_use_the_same_backend(self):
        model = Order(order(), "free", {})
        with patch.object(native, "library") as library:
            normal = native.Native(model)
            library.assert_called_with(native.LIB)
            self.assertEqual(normal.population_lib, native.POPULATION_LIB)
            b911 = native.Native(model, b911=True)
            library.assert_called_with(native.B911_DIR / "libfinal.so")
            self.assertEqual(b911.population_lib, native.B911_DIR / "libpopulation.so")

    @unittest.skipUnless(strip.available(), "Requires the shared strip build")
    def test_b911_strip_accepts_an_initial_marker(self):
        request = dict(W=100, shapes=[order()["pieces"][0]["vertices"]], items=[[0, -1]],
                       initial=[[0, 0, 0]], seconds=0, threads=1, seed=911)
        output = subprocess.check_output(strip.B911_COMMAND, input=json.dumps(request), text=True, timeout=5)
        self.assertEqual(json.loads(output.splitlines()[0])["length_mm"], 40)

    @unittest.skipUnless((portfolio.NATIVE / "libtxnfp.so").is_file(), "Requires the B911 build")
    def test_shared_b911_geometry(self):
        from solver.cutting.b911.dean import Geometry, Narrow
        from solver.cutting.b911.tx import Oracle

        model = Order(order(), "free", {})
        geom = Geometry(model)
        lp = Narrow(model, model.items((2, 0, 0, 0)), [(0, 0, 0), (41, 0, 0)], 1,
                    reach=5, geometry=geom, options=None)
        rows, _ = geom.planes(lp.ids, lp.anchor, 5)
        self.assertGreater(len(rows), 0)
        self.assertEqual(lp.offset, 1)
        self.assertEqual(lp.update(rows), (len(rows), 0))
        self.assertEqual(lp.update(rows[:0]), (0, len(rows)))
        self.assertEqual(lp.update(rows), (0, len(rows)))
        point = Oracle(geom).project(lp.ids, lp.anchor, 1, 0, (41, 0), (0, 0, 60, 75))
        self.assertEqual(tuple(point), (41, 0))

    def test_b911_worker_exports_a_checked_plan(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "input.json").write_text(json.dumps(order()))
            order_worker.b911(folder, monotonic(), 1)
            result = json.loads((folder / "b911.json").read_bytes())
            self.assertTrue(Checker(order()).check(result)["valid"])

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
