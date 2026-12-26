from types import SimpleNamespace
from time import monotonic
from unittest import TestCase, skipUnless
from unittest.mock import patch

from final_checker import Checker
from solver import master, native, planner, rows
from solver.model import Shape
from solver.solver import Session


def request(**kw):
    inp = dict(W=100, order={"M": 3}, pieces=[
        dict(size="M", id="A", quantity=1, vertices=[[0,0],[40,0],[40,50],[0,50]])])
    return dict(input=inp, seconds=30, **kw)


def option(x):
    result = dict(markers=[dict(marker_id=1, spreads=[2, 1])], placements=[
        dict(marker_id=1, set_id=1, size="M", piece_id="A",
             vertices=[[x,0],[x+40,0],[x+40,50],[x,50]])])
    return dict(name="test", valid=True, result=result)


class TestCuttingPlan(TestCase):
    @patch("solver.solver.os.sched_getaffinity", return_value=set(range(32)))
    @patch("solver.planner.solve_order")
    def test_checked_candidates(self, engine, affinity):
        engine.return_value = dict(status="OK", plans=[option(x) for x in (-1,0,0,1,2)])
        for mode, expected in (("free","free_180"), ("fixed","all_one_way"), ("set","per_set_one_way")):
            with self.subTest(mode=mode):
                s = Session(request(rotation=mode, limits=dict(max_layers=2, max_sets=1,
                                                               max_length_mm=60)))
                with patch.object(s, "preview_order"):
                    out = s.run()["candidates"]
                opts = engine.call_args.kwargs
                self.assertEqual((opts["mode"], opts["threads"], opts["seed"]), (expected,16,1))
                self.assertEqual((opts["max_plies"], opts["max_sets"], opts["max_length"]), (2,1,60))
                self.assertEqual([c["score"]["length_mm"] for c in out], [120,123,126])
                self.assertTrue(s.failures)

    @patch("solver.solver.os.sched_getaffinity", return_value={0,1,2,3})
    @patch("solver.planner.solve_order")
    def test_limits_and_stop(self, engine, affinity):
        with self.assertRaises(ValueError):
            Session(request(), stop=lambda: True).run()
        short = Session(dict(request(), seconds=1))
        self.assertTrue(short.run()["candidates"])
        engine.assert_not_called()
        engine.return_value = dict(status="FAILED", reasons=["no valid plan"], plans=[])
        self.assertTrue(Session(request(seed=911)).run()["candidates"])
        self.assertEqual(engine.call_args.kwargs["threads"],4)
        self.assertEqual(engine.call_args.kwargs["seed"],911)

    @patch("solver.planner.solve_order")
    def test_large_sets_opt_in_keeps_seed(self, engine):
        engine.return_value = dict(status="OK", plans=[])
        for options in ({}, {"large_sets": True}):
            with self.subTest(options=options):
                Session(request(**options)).run()
                self.assertEqual(engine.call_args.kwargs["seed"], 1)
                self.assertIs(engine.call_args.kwargs["large_sets"], bool(options))
        with self.assertRaises(ValueError):
            Session(request(large_sets="false"))

    @patch("solver.planner.solve_fixed_ratio")
    def test_marker_ratio(self, engine):
        engine.return_value = dict(status="FAILED", reasons=["no valid plan"], plans=[])
        out = Session(request(task="marker", mix={"M": 2})).run()
        self.assertEqual(out["candidates"][0]["score"]["products"], 2)
        self.assertEqual(engine.call_args.args[1]["M"], 2)


class TestSetCaps(TestCase):
    def setUp(self):
        self.job = SimpleNamespace(order=[96], areas=[1000], W=100, pcs=21,
                                   max_sets=None, max_length=None)
        self.fabric = master.Fabric(1.0, 10, lo=1, hi=3)

    def test_probe_budget(self):
        self.assertEqual(master.extra_set_caps(self.job, self.fabric, 15), [])
        self.assertEqual(master.extra_set_caps(self.job, self.fabric, 60), [8, 12])
        self.fabric.hi = 16
        self.assertEqual(master.extra_set_caps(self.job, self.fabric, 300), [24, 32])

    def test_probe_limits(self):
        for field, value, expected in (
            ("order", [9], [8, 9]),
            ("max_sets", 2, []),
            ("max_sets", 12, [8, 12]),
            ("max_length", 110, [8, 10]),
            ("pcs", 48, [8, 12, 16]),
        ):
            with self.subTest(field=field, value=value), patch.object(self.job, field, value):
                self.assertEqual(master.extra_set_caps(self.job, self.fabric, 300), expected)

    def test_large_caps_preserve_small_plans(self):
        extra = master.extra_set_caps(self.job, self.fabric, 300)
        plans = master.propose(self.job.order, self.job.areas, self.job.W, self.fabric, extra_caps=extra)
        sizes = [max(sum(ratio) for ratio, _ in plan) for _, plan in plans]
        self.assertEqual(sizes, [32, 24, 16, 12, 8, 3, 2, 1])
        for _, plan in plans:
            self.assertEqual(sum(sum(ratio) * plies for ratio, plies in plan), 96)


class TestRowCompression(TestCase):
    def test_plan_uses_real_lengths_and_exact_demand(self):
        pool = {(1, 0): (50, []), (0, 1): (60, []), (1, 1): (80, [])}
        warm = {(1, 0): 3, (0, 1): 2}
        plan = rows.choose([3, 2], pool, warm, .5, 1)
        self.assertEqual(plan, {(1, 0): 1, (1, 1): 2})
        self.assertLess(rows.cost(pool, plan), rows.cost(pool, warm))
        self.assertEqual(rows.choose([2, 3], {(1, 1): (50, [])}, {}, .5, 1), {})

    @patch("solver.planner.Core")
    @patch("solver.planner.measure_fabric", return_value=master.Fabric(1., 10.))
    @patch("solver.master.propose", return_value=[])
    @patch("solver.rows.search")
    def test_row_plan_survives_empty_native_search(self, search, propose, measure, core):
        search.return_value = option(0)["result"], {"improved": 1}
        result = planner.solve_order(request()["input"], seconds=90, threads=2, large_sets=True)
        self.assertEqual(search.call_args.args[2:4], (2, 1))
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["row_search"]["improved"], 1)
        self.assertTrue(result["plans"][0]["valid"])
        search.reset_mock()
        planner.solve_order(request()["input"], seconds=90, threads=2)
        search.assert_not_called()

    def test_no_search_when_cancelled_or_locked(self):
        data = request()["input"]
        data["pieces"][0]["quantity"] = 4
        job = native.Job(data, "free_180", None, None, None, None)
        with patch("solver.rows.library") as library:
            self.assertEqual(rows.search(job, 12, 1, 1, lambda: True), (None, {}))
            job.angle_locks = [dict(piece_id="A", angle=0)]
            self.assertEqual(rows.search(job, 12, 1, 1), (None, {}))
            library.assert_not_called()

    @skipUnless(all((native.LIB / name).is_file() for name in ("strip", "librows.so")),
                "build with ./build-finals.sh --large-sets")
    def test_compact_and_export_with_split_layers(self):
        data = request()["input"]
        data["pieces"][0]["quantity"] = 4
        job = native.Job(data, "all_one_way", 2, 1, 400, None)
        shapes = [Shape.read(p) for p in job.pieces]
        mix = (1,)
        with patch("solver.rows.mixes", return_value=[mix]):
            made = rows.make_rows(job, shapes, rows.library(), 1, 1, monotonic() + 1, lambda: False, True)
        self.assertIn(mix, made)
        raw = 340., [(x, 0, 0) for x in (0, 100, 200, 300)]
        compact = rows.compress(job, shapes, mix, raw, 1, monotonic() + .5, lambda: False)
        self.assertLess(compact[0], raw[0])
        for row in (made[mix], compact):
            result = rows.export(job, shapes, {mix: row}, {mix: 3})
            self.assertEqual(result["markers"][0]["spreads"], [2, 1])
            score = Checker(data).check(result, rotation="fixed",
                                        limits=dict(max_layers=2, max_sets=1, max_length_mm=400))
            self.assertTrue(score["valid"], score["errors"])
