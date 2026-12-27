import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from time import monotonic
from unittest import TestCase, skipUnless
from unittest.mock import patch

from final_checker import Checker
from solver import master, native, planner, rows, turn
from solver.model import Shape
from solver.solver import Session, solve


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
    def test_three_distinct_small_orders(self):
        for mode in ("fixed", "set", "free"):
            for count in (1, 2, 3):
                for layers in (1, 10):
                    with self.subTest(mode=mode, count=count, layers=layers):
                        req = request(rotation=mode, limits=dict(max_sets=1, max_layers=layers, max_length_mm=40))
                        req["seconds"] = count
                        req["input"]["order"]["M"] = count
                        if mode == "free":
                            req["angles"] = [dict(piece_id="A", angle=180)]
                        out = solve(req)
                        plans = out["candidates"]
                        self.assertEqual(out["best"], 0)
                        self.assertEqual(len({json.dumps(c["result"], sort_keys=True) for c in plans}), 3)
                        for c in plans:
                            score = Checker(req["input"]).check(c["result"], rotation=mode,
                                                               limits=req["limits"], angles=req.get("angles"))
                            self.assertTrue(score["valid"], score)
                            self.assertLessEqual(score["utilization_pct"], plans[0]["score"]["utilization_pct"])

    def test_no_duplicate_for_unique_exact_fit(self):
        req = request(rotation="fixed", limits=dict(max_sets=1, max_layers=1, max_length_mm=40))
        req["input"].update(W=50, order={"M": 1})
        out = solve(dict(req, seconds=1))
        self.assertEqual(len(out["candidates"]), 1)
        self.assertIn("1/3", out["warnings"][0])

    def test_exact_width_can_change_mix_or_layout(self):
        req = request(rotation="fixed", limits=dict(max_sets=2, max_layers=1, max_length_mm=80))
        req["seconds"] = 1
        piece = req["input"]["pieces"][0]
        req["input"].update(W=50, order={"S": 1, "M": 1, "L": 1},
                            pieces=[dict(piece, size=s) for s in ("S", "M", "L")])
        plans = solve(req)["candidates"]
        self.assertEqual(len(plans), 3)
        self.assertEqual(len({str([m["mix"] for m in c["score"]["markers"]]) for c in plans}), 3)
        req["input"].update(W=100, order={"M": 1}, pieces=[dict(piece, quantity=2)])
        plans = solve(req)["candidates"]
        self.assertEqual([p["score"]["length_mm"] for p in plans], [40, 80, 80])

    @patch("solver.planner.solve_order")
    def test_deep_search_cannot_replace_a_better_preview(self, engine):
        engine.return_value = dict(plans=[option(10)], row_search={"improved": 1})
        history = []
        result = solve(request(large_sets=True), publish=history.append)
        self.assertEqual(result["row_search"]["improved"], 1)
        self.assertEqual(result["candidates"][0]["score"]["utilization_pct"],
                         max(r["candidates"][0]["score"]["utilization_pct"] for r in history))
        engine.side_effect = OSError("optional engine failed")
        fallback = solve(request(large_sets=True))
        self.assertIn("gián đoạn", " ".join(fallback["warnings"]))
        self.assertEqual(fallback["candidates"][0]["result"], result["candidates"][0]["result"])

    def test_grouped_preview_improves_utilization(self):
        history = []
        result = solve(dict(request(), seconds=1), publish=history.append)
        scores = [out["candidates"][0]["score"]["utilization_pct"] for out in history]
        self.assertEqual(scores, sorted(scores))
        self.assertGreater(scores[-1], scores[0])
        self.assertEqual(len(result["candidates"]), 3)
        self.assertGreater(result["limits"]["max_sets"], 1)

    @patch("solver.planner.solve_order")
    def test_angle_rules_in_preview_and_planner(self, engine):
        rules = [dict(piece_id=42, angle=180, size=None)]
        req = request(rotation="free", angles=rules, large_sets=True)
        req["input"]["pieces"][0].update(id=42, quantity=2)
        bad = solve(dict(req, angles=[], seconds=1))["candidates"][0]
        engine.return_value = dict(plans=[dict(bad, valid=True)])
        snapshots = []
        session = Session(req, publish=snapshots.append)
        result = session.run()
        self.assertEqual(engine.call_args.kwargs["angle_locks"], [dict(size="M", piece_id=42, angle=180)])
        self.assertTrue(session.failures)
        self.assertIn("nén theo hàng", " ".join(result["warnings"]))
        for out in snapshots + [result]:
            for c in out["candidates"]:
                self.assertEqual(set(c["score"]["angles"]), {180})
        for malformed in ([rules[0], rules[0]], [dict(rules[0], angle=180.)],
                          [dict(rules[0], piece_id="42")], None):
            with self.assertRaises(ValueError):
                Session(dict(req, angles=malformed))
        with self.assertRaisesRegex(ValueError, "Tự do"):
            Session(dict(req, rotation="set"))

    @patch("solver.planner.solve_fixed_ratio")
    def test_marker_and_edit_ignore_deep_mode_but_keep_angles(self, engine):
        engine.return_value = dict(plans=[], alerts=["unexpected warning"])
        req = request(task="marker", rotation="free", angles=[dict(piece_id="A", angle=180)],
                      large_sets=True, mix={"M": 2})
        out = solve(req)
        self.assertNotIn("large_sets", engine.call_args.kwargs)
        self.assertEqual(engine.call_args.kwargs["angle_locks"], [dict(size="M", piece_id="A", angle=180)])
        self.assertFalse(out["warnings"])
        self.assertEqual(out["candidates"][0]["score"]["angles"], [180, 180])
        edit = dict(req, initial=out["candidates"][0]["result"], target_marker=1, seconds=.1,
                    angles=[dict(piece_id="A", size="M", angle=0)])
        edited = solve(edit)
        self.assertFalse(edited["warnings"])
        self.assertEqual(edited["candidates"][0]["score"]["angles"], [0, 0])
        conflict = dict(piece_id="A", size="M", angle=180, set_id=1, marker_id=1, copy=0)
        with self.assertRaisesRegex(ValueError, "khác góc"):
            solve(dict(edit, constraints=[conflict]))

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


class TestAnyRotation(TestCase):
    def test_presets_hold_through_all_order_and_marker_publications(self):
        req = dict(request(rotation="any"), seconds=.45)
        data = req["input"]
        p = data["pieces"][0]
        data["pieces"] = [dict(p, id=pid, quantity=qty, vertices=[[0, 0], [w, 0], [w, h], [0, h]])
                          for pid, qty, w, h in [("A", 2, 25, 18), ("B", 1, 23, 28), ("C", 1, 60, 21)]]
        original = json.dumps(data)
        rules = [dict(size="M", piece_id="A", angle=90), dict(piece_id="B", angle=37.5)]
        for task, mix in (("order", None), ("marker", {"M": 2})):
            snapshots = []
            out = solve(dict(req, angles=rules, task=task, mix=mix), publish=snapshots.append)
            self.assertEqual(len(out["candidates"]), 3 if task == "order" else 1)
            self.assertTrue(snapshots)
            for response in snapshots + [out]:
                for candidate in response["candidates"]:
                    result = candidate["result"]
                    score = Checker(data).check(result, rotation="any", angles=rules, mix=mix)
                    self.assertTrue(score["valid"], score)
                    for row, angle in zip(result["placements"], score["angles"]):
                        if row["piece_id"] == "A":
                            self.assertAlmostEqual(angle, 90)
                        elif row["piece_id"] == "B":
                            self.assertAlmostEqual(angle, 37.5)
            self.assertEqual(json.dumps(data), original)
        with self.assertRaisesRegex(ValueError, "giác lại"):
            Session(dict(req, angles=rules, initial=result, target_marker=1))

    def test_any_preset_width_and_angle_range(self):
        req = request(rotation="any")
        req["input"]["W"] = 35
        with self.assertRaisesRegex(ValueError, "A.*khổ vải.*90°"):
            Session(dict(req, angles=[dict(piece_id="A", angle=90)]))
        for value in (-1, 360, float("inf"), float("nan"), True):
            with self.assertRaisesRegex(ValueError, "360°"):
                Session(dict(req, angles=[dict(piece_id="A", angle=value)]))

    @patch("solver.turn.improve", return_value=iter(()))
    @patch("solver.planner.solve_fixed_ratio", return_value={"plans": []})
    @patch("solver.planner.solve_order", return_value={"plans": []})
    def test_any_planners_lock_only_the_pre_rotated_size(self, order, marker, improve):
        req = request(rotation="any", angles=[dict(piece_id="A", size="M", angle=37.5)])
        data = req["input"]
        data["order"]["S"] = 2
        data["pieces"].append(dict(data["pieces"][0], size="S"))
        expected = Shape.read(data["pieces"][0]).turned(37.5)
        solve(req)
        solve(dict(req, task="marker", mix={"S": 1, "M": 1}))
        for planner_call in (order.call_args, marker.call_args):
            pieces = planner_call.args[0]["pieces"]
            self.assertEqual(pieces[0]["vertices"], expected.points)
            self.assertEqual(pieces[1], data["pieces"][1])
            self.assertEqual(planner_call.kwargs["angle_locks"], [dict(piece_id="A", size="M", angle=0)])

    def test_missing_binary_returns_half_turn_preview(self):
        req = dict(request(), seconds=.3)
        baseline = solve(dict(req, rotation="free"))
        with TemporaryDirectory() as tmp, patch("solver.turn.binary", return_value=Path(tmp) / "turn"):
            out = solve(dict(req, rotation="any"))
        self.assertTrue(out["outside_brief"])
        self.assertNotIn("outside_brief", baseline)
        self.assertEqual(out["rotation"], "any")
        self.assertIn("0° và 180°", " ".join(out["warnings"]))
        self.assertEqual([c["result"] for c in out["candidates"]], [c["result"] for c in baseline["candidates"]])

    def test_repack_preserves_arbitrary_lock_and_edited_incumbent(self):
        req = dict(request(rotation="any"), seconds=.45)
        req["input"]["order"] = {"M": 1}
        piece = req["input"]["pieces"][0]
        piece["quantity"] = 2
        shape = Shape.read(piece)
        row = dict(marker_id=1, set_id=1, size="M", piece_id="A")
        locked = shape.vertices((3, 4, 37.5))
        initial = dict(markers=[dict(marker_id=1, spreads=[1])],
                       placements=[dict(row, vertices=locked), dict(row, vertices=shape.vertices((140, 10, 22.8)))])
        rule = dict(row, copy=0, x=3, y=4, angle=37.5)
        edit = dict(req, initial=initial, target_marker=1, constraints=[rule], limits=dict(max_length_mm=240))
        snapshots = []
        result = solve(edit, publish=snapshots.append)
        before = Checker(req["input"]).check(initial, rotation="any", constraints=[rule])
        self.assertTrue(before["valid"], before)
        self.assertGreater(len(snapshots), 1)
        for response in snapshots + [result]:
            self.assertTrue(response["outside_brief"])
            best = response["candidates"][0]
            self.assertEqual(best["result"]["placements"][0]["vertices"], locked)
            checked = Checker(req["input"]).check(best["result"], rotation="any", constraints=[rule])
            self.assertTrue(checked["valid"], checked)
            self.assertLessEqual(checked["length_mm"], before["length_mm"])
        angle_only = dict(row, copy=1, angle=228.25)
        forced = solve(dict(edit, constraints=[rule, angle_only], seconds=.1))
        self.assertAlmostEqual(forced["candidates"][0]["score"]["angles"][1], 228.25)
        for invalid in (360, -1, True, None, float("inf")):
            with self.assertRaises(ValueError):
                Session(dict(edit, constraints=[dict(rule, angle=invalid)]))

    @skipUnless(turn.binary().is_file(), "build with ./build-finals.sh --large-sets")
    def test_rotated_seed_when_half_turns_cannot_fit(self):
        req = dict(request(rotation="any"), seconds=.35, limits=dict(max_sets=1, max_layers=1, max_length_mm=21))
        piece = req["input"]["pieces"][0]
        piece["vertices"] = Shape.read(dict(piece, vertices=[[0, 0], [20, 0], [20, 80], [0, 80]])).vertices((2, 3, 322.5))
        with self.assertRaises(ValueError):
            solve(dict(req, rotation="free"))
        result = solve(req)
        self.assertEqual(len(result["candidates"]), 3)
        for c in result["candidates"]:
            score = Checker(req["input"]).check(c["result"], rotation="any", limits=req["limits"])
            self.assertTrue(score["valid"], score)
            self.assertAlmostEqual(score["angles"][0] % 180, 37.5, places=4)

    @skipUnless(turn.binary().is_file(), "build with ./build-finals.sh --large-sets")
    def test_continuous_stream_checks_every_improvement(self):
        data = json.loads(Path(__file__).with_name("fixtures").joinpath("one-size.json").read_text())
        snapshots = []
        with patch("solver.turn.improve", wraps=turn.improve) as search:
            result = solve(dict(input=data, rotation="any", seconds=.7), publish=snapshots.append)
        self.assertTrue(search.called)
        self.assertEqual(len(result["candidates"]), 3)
        best = []
        for response in snapshots + [result]:
            values = []
            for c in response["candidates"]:
                score = Checker(data).check(c["result"], rotation="any")
                self.assertTrue(score["valid"], score)
                values.append(score["utilization_pct"])
            self.assertEqual(values, sorted(values, reverse=True))
            best.append(values[0])
        self.assertEqual(best, sorted(best))
        self.assertTrue(any(angle not in (0, 180) for c in result["candidates"] for angle in c["score"]["angles"]))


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
        result = planner.solve_order(request()["input"], seconds=28, requested_seconds=30,
                                     threads=2, large_sets=True)
        self.assertEqual(search.call_args.args[2:4], (2, 1))
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["row_search"]["improved"], 1)
        self.assertTrue(result["plans"][0]["valid"])
        search.reset_mock()
        planner.solve_order(request()["input"], seconds=90, threads=2)
        search.assert_not_called()
        locked = planner.solve_order(request()["input"], seconds=90, threads=2, large_sets=True,
                                     angle_locks=[dict(piece_id="A", angle=180)])
        self.assertIn(planner.ROW_ANGLE_ALERT, locked["alerts"])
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
