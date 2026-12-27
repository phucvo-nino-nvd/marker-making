"""Independent examples and counterexamples for the Cutting Plan final."""

import copy
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from final_checker import Checker, SIZES, aggregate, check, validate_input

ROOT = Path(__file__).resolve().parents[1]


def rect(dx=10, dy=10):
    return [[0, 0], [dx, 0], [dx, dy], [0, dy]]


def pattern(size="M", pid="R1", vertices=None, quantity=1):
    return dict(id=pid, size=size, quantity=quantity, vertices=vertices or rect())


def placed(piece, sid=1, mid=1, x=0, y=0, angle=0):
    sign = -1 if angle else 1
    vs = piece["vertices"]
    x0 = min(sign * u for u, _ in vs)
    y0 = min(sign * v for _, v in vs)
    return dict(marker_id=mid, set_id=sid, size=piece["size"], piece_id=piece["id"],
                vertices=[[sign * u - x0 + x, sign * v - y0 + y] for u, v in vs])


def turned(piece, angle, x=0., y=0.):
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    pts = [(u*c-v*s, u*s+v*c) for u, v in piece["vertices"]]
    left, bottom = map(min, zip(*pts))
    return dict(placed(piece), vertices=[[u-left+x, v-bottom+y] for u, v in pts])


def plan(placements, *spreads):
    markers = [dict(marker_id=i, spreads=h) for i, h in enumerate(spreads or [[1]], 1)]
    return dict(markers=markers, placements=placements)


def example_one():
    s, m = pattern("S", vertices=rect(60, 80)), pattern("M", vertices=rect(64, 84))
    inp = dict(W=1500, order={"S": 60, "M": 30}, pieces=[s, m])
    res = plan([placed(s), placed(s, 2, x=60, angle=180), placed(m, 3, x=120)], [30])
    return inp, res


def example_two():
    dims = [(60, 80), (64, 84), (68, 88), (72, 92)]
    pieces = [pattern(s, vertices=rect(dx, dy)) for s, (dx, dy) in zip(SIZES, dims)]
    inp = dict(W=1500, order={"S": 200, "M": 275, "L": 250, "XL": 200}, pieces=pieces)
    coords = [[(0, 0), (0, 80), (1, 160), (1, 244), (2, 328), (2, 416), (3, 504), (3, 596)],
              [(0, 0), (1, 80), (2, 164), (3, 252)], [(1, 0), (2, 84)], [(1, 0)]]
    res = plan([placed(pieces[idx], sid, mid, y=y) for mid, rows in enumerate(coords, 1)
                for sid, (idx, y) in enumerate(rows, 1)], [80], [40], [50], [25])
    return inp, res


class CheckCase(unittest.TestCase):
    def good(self, inp, result, **kw):
        r = check(inp, result, **kw)
        self.assertTrue(r["valid"], r["errors"])
        self.assertEqual(r["errors"], [])
        self.assertEqual(json.loads(json.dumps(r, allow_nan=False)), r)
        return r

    def bad(self, inp, result, **kw):
        r = check(inp, result, **kw)
        self.assertFalse(r["valid"], r)
        self.assertTrue(r["errors"])
        self.assertEqual(json.loads(json.dumps(r, allow_nan=False)), r)
        return r["errors"][0]


class ReportTests(CheckCase):
    def test_piece_angles_cover_sizes_and_copies_even_after_cache_hit(self):
        small = pattern("S", pid=7, quantity=2)
        medium = pattern("M", pid=7)
        inp = dict(W=10, order={"S": 1, "M": 1}, pieces=[small, medium])
        result = plan([placed(small, angle=180), placed(small, angle=180, x=10),
                       placed(medium, sid=2, x=20)])
        checker = Checker(inp)
        rules = [dict(size="S", piece_id=7, angle=180), dict(size="M", piece_id=7, angle=0)]
        self.assertTrue(checker.check(result, angles=rules)["valid"])
        all_sizes = dict(piece_id=7, angle=180)
        for rule in (all_sizes, dict(all_sizes, size=None)):
            score = checker.check(result, angles=[rule])
            self.assertFalse(score["valid"])
            self.assertIn("M · 7", score["errors"][0])
        result["placements"][1] = placed(small, x=10)
        self.assertIn("7 #2", self.bad(inp, result, angles=rules))
        result["placements"][1] = placed(small, x=10, angle=180)
        result["placements"][2] = placed(medium, sid=2, x=20, angle=180)
        self.good(inp, result, angles=[all_sizes])

    def test_invalid_piece_angle_rules(self):
        inp, result = example_one()
        rule = dict(size="M", piece_id="R1", angle=0)
        self.good(inp, result, angles=[rule])
        for mode in ("fixed", "set"):
            message = self.bad(inp, result, rotation=mode, angles=[rule])
            self.assertIn("Tự do", message)
            self.assertIn("Xoay mọi góc", message)
        for invalid in ("0", 0., False, 1, 90, -180, None):
            self.bad(inp, result, angles=[dict(rule, angle=invalid)])
        for angles in ({}, [None], [{}], [dict(rule, size="L")], [dict(rule, piece_id="missing")],
                       [dict(rule, set_id=2)], [rule, rule], [rule, dict(rule, size=None, angle=180)]):
            self.bad(inp, result, angles=angles)

    def test_almost_parallel_contact_in_both_orders(self):
        # Reduced from two numerically touching placements. On GEOS 3.14
        # the DE-9IM and triangulation predicates disagree in one direction.
        left = pattern(pid='A', vertices=[
            [8914.504884220905,573.0626368582591], [8911.755884220906,555.4076368582591],
            [8905.057884220905,512.3646368582592], [8956.754884220905,553.9826368582592],
            [8956.754884220905,1454.0616368582591], [8955.875884220904,1459.7156368582591],
            [8955.128884220905,1464.5036368582591], [8911.011884220905,1457.4246368582592],
            [8914.504884220905,1434.9816368582592]])
        right = pattern(pid='B', vertices=[
            [8873.638308076119,601.7256368582591], [8859.83630807612,512.364636858259],
            [8903.95630807612,505.2856368582591], [8910.654308076118,548.3286368582592],
            [8911.53330807612,553.9826368582592], [8913.415308076119,566.0696368582592],
            [8913.415308076119,1441.9736368582592], [8911.53330807612,1454.0616368582591],
            [8910.654308076118,1459.7156368582591]])
        inp = dict(pieces=[left,right], order={'M':1}, W=1500)
        rows = [dict(marker_id=1, set_id=1, piece_id=p['id'], size='M', vertices=p['vertices'])
                for p in inp['pieces']]
        for order in [rows, rows[::-1]]:
            self.good(inp, plan(order))
            moved = copy.deepcopy(order)
            for r in moved:
                if r["piece_id"] == 'B':
                    for v in r["vertices"]:
                        v[0] += .05
            self.bad(inp, plan(moved))

    def test_example_1(self):
        inp, res = example_one()
        self.assertEqual(res["placements"][1]["vertices"], [[120, 80], [60, 80], [60, 0], [120, 0]])
        for mode in ("set", "free"):
            r = self.good(inp, res, rotation=mode, elapsed_s=4.52)
            self.assertEqual(r["length_mm"], 184 * 30)
            self.assertEqual(r["angles"], [0, 180, 0])
            self.assertEqual(r["marker_count"], 1)
            self.assertEqual(r["markers"][0]["mix"], dict(S=2, M=1, L=0, XL=0))
            self.assertEqual(r["markers"][0]["area_mm2"], 60 * 80 * 2 + 64 * 84)
            self.assertEqual(r["elapsed_s"], 4.52)
            self.assertEqual(r["produced"], dict(S=60, M=30, L=0, XL=0))
        self.bad(inp, res, rotation="fixed")
        self.bad(inp, res, rotation="unrestricted")

    def test_example_2_all_eight_metrics(self):
        inp, res = example_two()
        r = self.good(inp, res, rotation="fixed", elapsed_s=120)
        self.assertEqual(r["marker_count"], 4)
        self.assertEqual(r["spread_count"], 4)
        self.assertEqual(r["products"], 925)
        self.assertEqual(r["produced"], inp["order"])
        self.assertEqual([m["length_mm"] for m in r["markers"]], [72, 72, 68, 64])
        self.assertEqual([m["layers"] for m in r["markers"]], [80, 40, 50, 25])
        self.assertEqual(r["angles"], [0] * 15)
        a, b, c, d = 60 * 80, 64 * 84, 68 * 88, 72 * 92
        area = a * 200 + b * 275 + c * 250 + d * 200
        fabric = (72 * 120 + 68 * 50 + 64 * 25) * 1500
        self.assertEqual(r["area_mm2"], area)
        self.assertEqual(r["fabric_mm2"], fabric)
        self.assertAlmostEqual(r["utilization_pct"], 100 * area / fabric)
        self.assertAlmostEqual(r["markers"][2]["utilization_pct"], 100 * (b + c) / (68 * 1500))
        self.assertAlmostEqual(r["length_mm"], fabric / 1500)
        self.assertAlmostEqual(r["average_m"], fabric / 1500 / 925 / 1000)
        m_share = 72 * 120 * b / (a+b+c+d) + 68 * 50 * b / (b+c) + 64 * 25
        self.assertAlmostEqual(r["per_size_m"]["M"], m_share / 275 / 1000)
        self.assertAlmostEqual(sum(inp["order"][s] * rate for s, rate in r["per_size_m"].items()),
                               r["length_mm"] / 1000)
        self.assertAlmostEqual(r["waste_m"], (fabric - area) / 1500 / 1000)
        self.assertEqual(r["elapsed_s"], 120)

    def test_pool_area_and_total_elapsed(self):
        a = self.good(*example_one(), elapsed_s=25)
        b = self.good(dict(W=10, order={"M": 1}, pieces=[pattern()]), plan([placed(pattern())]), elapsed_s=3)
        failed = {"valid": False, "elapsed_s": 2, "length_mm": 999999, "area_mm2": 999999}
        total = aggregate(iter([a, failed, b]))
        self.assertEqual(total["valid_count"], 2)
        self.assertEqual(total["invalid_count"], 1)
        self.assertEqual(total["elapsed_s"], 30)
        self.assertEqual(total["length_mm"], 184 * 30 + 10)
        self.assertEqual(total["area_mm2"], a["area_mm2"] + 100)
        self.assertEqual(total["fabric_mm2"], 1500 * 184 * 30 + 100)
        self.assertAlmostEqual(total["utilization_pct"], 100 * total["area_mm2"] / total["fabric_mm2"])
        self.assertNotAlmostEqual(total["utilization_pct"], (a["utilization_pct"] + b["utilization_pct"]) / 2)
        self.assertIsNone(aggregate([failed])["utilization_pct"])
        self.assertIsNone(aggregate([])["utilization_pct"])

    def test_spreads_limits_partial_and_tolerance(self):
        inp, res = example_one()
        res["markers"][0]["spreads"] = [14, 15, 1]
        lim = dict(max_layers=15, max_sets=3, max_length_mm=183.99)
        r = self.good(inp, res, limits=lim)
        self.assertEqual(r["spread_count"], 3)
        self.assertEqual(r["products"], 90)
        self.good(inp, res, limits={})
        self.good(inp, res, limits={"max_layers": "", "max_sets": None})
        for key, value in (("max_layers", 14), ("max_sets", 2), ("max_length_mm", 183.989),
                           ("max_layers", False), ("max_sets", 3.0), ("max_sets", -2),
                           ("max_length_mm", 0), ("max_length_mm", math.inf), ("max_lenght_mm", 10)):
            self.bad(inp, res, limits={key: value})

    def test_single_mix_is_a_separate_task(self):
        inp, res = example_one()
        mix = dict(S=2, M=1)
        self.bad(inp, res, mix=mix)
        res["markers"][0]["spreads"] = [1]
        self.bad(inp, res)
        r = self.good(inp, res, mix=mix)
        self.assertEqual(r["products"], 3)
        self.assertEqual(r["length_mm"], 184)
        for bad in ({}, {"S": 1}, {"S": 2, "M": 1, "XXL": 0}, {"M": -1}, {"M": True}, "auto"):
            self.bad(inp, res, mix=bad)
        self.bad(*example_two(), mix=example_two()[0]["order"])

    def test_lengths_from_origin_and_width_from_file(self):
        p = pattern(vertices=rect(3, 1390))
        inp = dict(W=1390, order={"M": 2}, pieces=[p])
        r = self.good(inp, plan([placed(p, x=101)], [2]))
        self.assertEqual(r["length_mm"], 208)
        self.assertEqual(r["fabric_mm2"], 208 * 1390)
        self.assertEqual(r["per_size_m"], {"M": 0.104})
        self.bad(inp, plan([placed(p, x=101)], [2]), limits={"max_length_mm": 100})

    def test_real_input_catalogues(self):
        if not (ROOT / "data" / "final").is_dir():
            self.skipTest("Install the public fixtures to check the 11 organizer inputs")
        totals = []
        for path in sorted((ROOT / "data" / "final").glob("*.json")):
            inp = json.loads(path.read_text())
            self.assertIsNone(validate_input(inp))
            catalogue = Checker(inp)
            totals.append(math.fsum(catalogue.unit[s] * q for s, q in inp["order"].items()))
        self.assertEqual(len(totals), 11)
        self.assertAlmostEqual(math.fsum(totals), 9072692379.123867, places=4)


class GeometryTests(CheckCase):
    def test_any_presets_use_original_vertices_for_each_copy(self):
        s = pattern("S", quantity=2)
        m = pattern("M")
        inp = dict(W=60, order={"S": 1, "M": 1}, pieces=[s, m])
        rules = [dict(size="S", piece_id="R1", angle=37.5), dict(size="M", piece_id="R1", angle=90)]
        result = plan([turned(s, 37.5), turned(s, 37.5, x=25), dict(turned(m, 90, x=50), set_id=2)])
        options = dict(rotation="any", angles=rules)
        checker = Checker(inp)
        self.assertTrue(checker.check(result, **options)["valid"])
        # Rules must still apply to geometry already in the cache.
        self.assertFalse(checker.check(result, rotation="any", angles=[dict(rules[0], angle=39)])["valid"])
        result["placements"][1]["vertices"][0][1] += .003
        self.good(inp, result, **options)
        result["placements"][1] = turned(s, 38, x=25)
        self.assertIn("R1 #2", self.bad(inp, result, **options))
        for value in (-1, 360, 500., math.inf, -math.inf, math.nan, None, False, "37.5"):
            error = self.bad(inp, result, rotation="any", angles=[dict(rules[0], angle=value)])
            self.assertIn("360°", error)
        self.assertIn("số nguyên", self.bad(inp, result, rotation="free", angles=rules))

    def test_any_angle_is_rigid_and_isolated_from_official_modes(self):
        p = pattern(vertices=[[-10, 400], [87, 398], [83, 440], [21, 456], [-9, 430]])
        inp = dict(W=200, order={"M": 1}, pieces=[p])
        checker = Checker(inp)
        for angle in (0, 180, 37.5, 92.123, 270., 359.98):
            res = plan([turned(p, angle, 2, 3)])
            score = checker.check(res, rotation="any")
            self.assertTrue(score["valid"], score)
            self.assertAlmostEqual(score["angles"][0], angle)
            self.assertIs(type(score["angles"][0]), int if angle in (0, 180) else float)
            if angle not in (0, 180):
                for mode in ("free", "fixed", "set"):
                    error = checker.check(res, rotation=mode)
                    self.assertFalse(error["valid"])
                    self.assertIn("0°/180°", error["errors"][0])
        for angle in (0, 37.5):
            row = turned(p, angle, 2, 3)
            for bad in ([[150-x, y] for x, y in row["vertices"]],
                        [[x*1.01, y*1.01] for x, y in row["vertices"]], row["vertices"][::-1]):
                for mode in ("any", "free"):
                    self.bad(inp, plan([dict(row, vertices=bad)]), rotation=mode)

    def test_continuous_lock_tolerance_and_limits(self):
        p = pattern(vertices=rect(25, 8))
        inp = dict(W=40, order={"M": 3}, pieces=[p])
        row = turned(p, 37.5, 2, 3)
        out = plan([row], [2, 1])
        lock = dict(marker_id=1, set_id=1, size="M", piece_id="R1", copy=0, angle=37.5, x=2, y=3)
        check_args = dict(rotation="any", constraints=[lock])
        r = self.good(inp, out, limits=dict(max_sets=1, max_layers=2, max_length_mm=30), **check_args)
        self.assertAlmostEqual(r["angles"][0], 37.5)
        for wrong in (37, -1, 360, math.nan, math.inf, True, "37.5"):
            self.bad(inp, out, rotation="any", constraints=[dict(lock, angle=wrong)])
        self.bad(inp, out, rotation="any", constraints=[dict(lock, x=2.02)])
        self.bad(inp, out, limits=dict(max_length_mm=22), **check_args)
        self.bad(inp, out, limits=dict(max_layers=1), **check_args)
        self.bad(dict(inp, W=19), out, **check_args)
        self.bad(dict(inp, order={"M": 4}), out, **check_args)
        self.bad(inp, out, rotation="any", angles=[dict(piece_id="R1", angle=0)])
        for mode in ("free", "fixed", "set"):
            self.bad(inp, plan([placed(p, x=2, y=3)], [3]), rotation=mode, constraints=[lock])
        # Rounded exports may need a translation other than the first vertex.
        row["vertices"][0][0] += .0099
        row["vertices"][2][0] -= .0099
        self.good(inp, out, **check_args)
        row["vertices"][1][0] += .12
        self.bad(inp, out, rotation="any")

    def test_any_angle_overlap_and_sets(self):
        p = pattern()
        inp = dict(W=60, order={"M": 2}, pieces=[p])
        a, b = turned(p, 37.5), dict(turned(p, 218.2, x=20), set_id=2)
        self.good(inp, plan([a, b]), rotation="any")
        self.bad(inp, plan([a, b]), rotation="any", limits={"max_sets": 1})
        self.bad(inp, plan([a, dict(turned(p, 215., x=1), set_id=2)]), rotation="any")

    def test_near_half_turns_snap_to_int_without_accepting_a_mirror(self):
        p = pattern(vertices=rect(30, 20))
        inp = dict(W=60, order={"M": 1}, pieces=[p])
        for value, expected in ((359.999, 0), (180.001, 180)):
            score = self.good(inp, plan([turned(p, value)]), rotation="any")
            self.assertEqual(score["angles"], [expected])
            self.assertIs(type(score["angles"][0]), int)
        narrow = pattern(vertices=rect(10, .001))
        reflected = placed(narrow)
        reflected["vertices"] = [[x, .001-y] for x, y in reflected["vertices"]]
        self.bad(dict(inp, pieces=[narrow]), plan([reflected]), rotation="any")

    def test_set_rotation_and_per_copy_locks(self):
        p = pattern(quantity=2)
        inp = dict(W=10, order={"M": 1}, pieces=[p])
        res = plan([placed(p), placed(p, x=10, angle=180)])
        lock = dict(marker_id=1, set_id=1, size="M", piece_id="R1", copy=1, x=10, y=0, angle=180)
        self.good(inp, res, constraints=[lock])
        angle = {k: v for k, v in lock.items() if k not in ("x", "y")}
        self.good(inp, res, constraints=[angle])
        self.good(inp, res, constraints=[dict(lock, x=10.01)])
        for bad in (dict(lock, copy=2), dict(lock, set_id=3), dict(lock, copy=0), dict(lock, angle=0),
                    dict(lock, angle=False), dict(lock, angle=360), dict(lock, x=10.011),
                    dict(lock, x=math.nan), dict(lock, y=None), dict(angle, y=1), dict(angle, copy=False),
                    dict(lock, piece_id="R1-DX"), {}):
            self.bad(inp, res, constraints=[bad])
        self.bad(inp, res, constraints=[lock, lock])
        self.bad(inp, res, rotation="set")
        res["placements"][0] = placed(p, angle=180)
        self.good(inp, res, rotation="set", constraints=[lock])
        self.bad(inp, res, rotation="fixed")

    def test_original_offsets_and_vertex_order(self):
        p = pattern(vertices=[[-1.25, 2000.1], [4, 1999.6], [1.125, 2002], [-1, 2001]])
        inp = dict(W=10, order={"M": 1}, pieces=[p])
        for angle in (0, 180):
            row = placed(p, angle=angle)
            self.assertEqual(self.good(inp, plan([row]))["angles"], [angle])
        row = placed(p)
        pts = row["vertices"]
        for bad in (pts[1:], pts + [pts[0]], pts[1:] + pts[:1], pts[::-1],
                    [[10-x, y] for x, y in pts], [[y, 10-x] for x, y in pts],
                    [[x*1.05, y] for x, y in pts], [[x, y, 0] for x, y in pts]):
            self.bad(inp, plan([dict(row, vertices=bad)]))

    def test_pointwise_tolerance_for_one_translation(self):
        p = pattern()
        inp = dict(W=12, order={"M": 1}, pieces=[p])
        for amount, valid in [(0.009, True), (0.01, True), (0.01001, False)]:
            item = placed(p, x=1)
            item["vertices"][0][0] -= amount
            item["vertices"][2][0] += amount
            (self.good if valid else self.bad)(inp, plan([item]))

    def test_bottom_left_and_top_tolerance(self):
        p = pattern()
        inp = dict(W=10, order={"M": 1}, pieces=[p])
        for x, y, good in [(-0.01, 0, True), (0, 0.01, True), (-0.0101, 0, False), (0, -0.01, True),
                           (0, -0.0105, False), (0, 0.015, False)]:
            (self.good if good else self.bad)(inp, plan([placed(p, x=x, y=y)]))

    def test_contact_horizontal_vertical_and_diagonal(self):
        for shape in (rect(), [[0, 0], [10, 0], [0, 10]]):
            p = pattern(vertices=shape, quantity=2)
            inp = dict(W=30, order={"M": 1}, pieces=[p])
            for d in (-1.0, 0.0, 0.0099, 0.01, 0.0101, 0.2):
                if len(shape) == 3:
                    shifts = [(1 - d/math.sqrt(2), 1 - d/math.sqrt(2))]
                else:
                    shifts = [(11-d, 1), (1, 11-d)]
                for x, y in shifts:
                    result = plan([placed(p, x=1, y=1), placed(p, x=x, y=y, angle=180)])
                    with self.subTest(len=len(shape), d=d, x=x, y=y):
                        (self.good if d <= 0.01 else self.bad)(inp, result)

    def test_concavity_boundary_and_thin_containment(self):
        p = pattern(vertices=[[0, 0], [10, 0], [10, 2], [2, 2], [2, 10], [0, 10]])
        q = pattern(pid="R1-DX", vertices=rect(8, 8))
        inp = dict(W=10, order={"M": 1}, pieces=[p, q])
        self.good(inp, plan([placed(p), placed(q, x=2, y=2)]))
        self.bad(inp, plan([placed(p), placed(q, x=1, y=2)]))
        # The two simultaneous contacts require a displacement (d, d).
        # Each individual projection is below the limit in both cases.
        for d in (0.007, 0.0071):
            result = plan([placed(p), placed(q, x=2-d, y=2-d)])
            (self.good if math.hypot(d, d) <= 0.01 else self.bad)(inp, result)
        # A narrow piece deeply inside another must not vanish through erosion.
        tiny = pattern(pid="R2", vertices=rect(0.001, 0.001))
        inp["pieces"] = [p, tiny]
        self.bad(inp, plan([placed(p), placed(tiny, x=1, y=1)]))
        x = pattern(pid="X", vertices=rect(10, 0.001))
        y = pattern(pid="Y", vertices=rect(0.001, 10))
        inp["pieces"] = [x, y]
        self.bad(inp, plan([placed(x, y=5), placed(y, x=5)]))

    def test_mirror_ids_are_distinct_and_missing_names_reported(self):
        p = pattern(quantity=2)
        dx = pattern(pid="R1-DX")
        inp = dict(W=10, order={"M": 1}, pieces=[p, dx])
        rows = [placed(p), placed(p, x=10), placed(dx, x=20)]
        self.good(inp, plan(rows))
        error = self.bad(inp, plan(rows[:-1]))
        self.assertIn("thiếu", error)
        self.assertIn("R1-DX", error)
        self.assertIn("thừa", self.bad(inp, plan(rows + [placed(p, x=30)])))
        self.bad(inp, plan(rows[:1] + rows[2:]))


class InputTests(CheckCase):
    def test_marker_structure_and_counts(self):
        inp, res = example_one()
        rows = res["placements"]
        marker = res["markers"][0]
        for h in ([True], [0], [], [-1, 31], [30.0], [29], [31], "30", [None], 30):
            self.bad(inp, plan(rows, h))
        for markers in ([], [marker, marker], [None], [dict(marker, marker_id=False)], [dict(marker, id=1)],
                        [marker, dict(marker, marker_id=2)], "markers"):
            self.bad(inp, dict(res, markers=markers))
        for key, val in (("marker_id", 2), ("marker_id", True), ("set_id", "2"), ("set_id", -1),
                         ("set_id", 3), ("set_id", True), ("set_id", 2), ("size", "XL"),
                         ("piece_id", "unknown"), ("size", "M"), ("size", []), ("vertices", None)):
            self.bad(inp, dict(res, placements=[dict(rows[0], **{key: val}), *rows[1:]]))
        for result in (None, [res], {}, dict(res, extra=1), dict(res, placements=None),
                       dict(res, placements=[]), dict(res, placements=[None]),
                       dict(res, placements=[dict(rows[0], angle=0), *rows[1:]])):
            self.bad(inp, result)

    def test_catalogue_invalid(self):
        inp, res = example_one()
        first, second = inp["pieces"]
        for bad in (None, [], {}, dict(inp, pieces=[None]), dict(inp, pieces=[first]),
                    dict(inp, pieces=[first, second, first]), dict(inp, pieces=[]), dict(inp, W=False),
                    dict(inp, W=math.nan), dict(inp, W=-1), dict(inp, W="1500"), dict(inp, order={}),
                    dict(inp, order={"S": -1}), dict(inp, order={"M": 0}), dict(inp, order={"L": 1}),
                    dict(inp, order={"S": True}), dict(inp, order={"S": 1.0}), dict(inp, order={"XS": 1})):
            with self.assertRaises(ValueError):
                validate_input(bad)
            self.bad(bad, res)
        for field, value in (("quantity", False), ("quantity", 0), ("quantity", -1), ("quantity", 1.0),
                             ("id", ""), ("id", {}), ("size", "invalid"), ("vertices", [[0, 0]]),
                             ("vertices", [[0, 0], [1, 1], [2, 2]]),
                             ("vertices", [[0, 0], [10, 10], [10, 0], [0, 10]])):
            bad = dict(inp, pieces=[dict(first, **{field: value}), second])
            with self.assertRaises(ValueError):
                validate_input(bad)

    def test_coordinate_types(self):
        inp, res = example_one()
        for bad in (None, False, "0", 10**400, math.nan, math.inf, -math.inf, [], {}, 1 + 2j):
            a, b = copy.deepcopy((inp, res))
            a["pieces"][0]["vertices"][0][0] = bad
            b["placements"][0]["vertices"][0][0] = bad
            self.bad(a, res)
            self.bad(inp, b)
        for invalid in (-1, 1e309, math.nan, True, [], 10**400):
            self.bad(inp, res, elapsed_s=invalid)
        p = pattern(vertices=rect(1, 0.005))
        self.bad(dict(W=1e-310, order={"M": 1}, pieces=[p]), plan([placed(p)]))
        self.bad(None, res, elapsed_s=10**400)

    def test_catalogue_isolation(self):
        inp, res = example_one()
        original = copy.deepcopy((inp, res))
        catalog = Checker(inp)
        r = catalog.check(res)
        self.assertTrue(r["valid"])
        r["markers"][0]["spreads"][0] = 144
        r["markers"][0]["mix"]["M"] = 0
        r["angles"][0] = 180
        self.assertEqual((inp, res), original)
        inp["pieces"][0]["vertices"][0][0] = 999
        inp["order"]["M"] = 1
        self.assertEqual(catalog.check(res), self.good(*original))
        res["placements"][0]["vertices"][0][0] = 999
        self.assertFalse(catalog.check(res)["valid"])

    def test_cached_geometry_still_checks_live_edits(self):
        inp, res = example_one()
        checker = Checker(inp)
        first = checker.check(res)
        self.assertTrue(first["valid"])
        self.assertEqual(first, checker.check(copy.deepcopy(res)))
        # Unchanged geometry, changed settings.
        self.assertFalse(checker.check(res, rotation="fixed")["valid"])
        self.assertFalse(checker.check(res, limits={"max_length_mm": 183})["valid"])
        self.assertFalse(checker.check(res, limits={"max_layers": 29})["valid"])
        lock = dict(marker_id=1, set_id=2, size="S", piece_id="R1", copy=0, x=61, y=0, angle=180)
        self.assertFalse(checker.check(res, constraints=[lock])["valid"])
        res["markers"][0]["spreads"] = [10, 20]
        self.assertEqual(checker.check(res)["spread_count"], 2)
        res["markers"][0]["spreads"] = [10, 19]
        self.assertFalse(checker.check(res)["valid"])
        res["markers"][0]["spreads"] = [30]
        # False compares equal to 0 in Python. A cached marker must still reject it.
        corner = res["placements"][0]["vertices"][0]
        for bad in (False, None, "0", 0.4, [], math.nan):
            corner[0] = bad
            self.assertFalse(checker.check(res)["valid"])
        corner[0] = 0
        self.assertEqual(first, checker.check(res))
        res["placements"][2] = placed(inp["pieces"][1], 3, x=119)
        self.assertFalse(checker.check(res)["valid"])
        res["placements"][2] = placed(inp["pieces"][1], 3, x=121)
        self.assertEqual(checker.check(res)["length_mm"], 185 * 30)

    def test_same_coordinates_reassigned_set_ids(self):
        p = pattern(quantity=2)
        inp = dict(W=10, order={"M": 2}, pieces=[p])
        rows = [placed(p, 1 + i//2, x=i*10, angle=180 if i >= 2 else 0) for i in range(4)]
        res = plan(rows)
        checker = Checker(inp)
        self.assertTrue(checker.check(res, rotation="set")["valid"])
        rows[0]["set_id"], rows[3]["set_id"] = 2, 1
        self.assertFalse(checker.check(res, rotation="set")["valid"])
        self.assertTrue(checker.check(res, rotation="free")["valid"])
        rows[0]["set_id"] = 1
        self.assertFalse(checker.check(res, rotation="free")["valid"])

    def test_cached_id_and_vertex_order(self):
        a = pattern(pid=1)
        b = pattern(pid="1", vertices=rect(11, 10))
        inp = dict(W=10, order={"M": 1}, pieces=[a, b])
        res = plan([placed(a), placed(b, x=10)])
        checker = Checker(inp)
        self.assertTrue(checker.check(res)["valid"])
        p, q = res["placements"]
        p["piece_id"], q["piece_id"] = "1", 1
        self.assertFalse(checker.check(res)["valid"])
        p["piece_id"], q["piece_id"] = 1, "1"
        q["vertices"].reverse()
        self.assertFalse(checker.check(res)["valid"])

    def test_bounded_cache_matches_fresh_checks_after_eviction(self):
        p = pattern()
        inp = dict(W=10, order={"M": 1}, pieces=[p])
        checker = Checker(inp)
        for i in [*range(48), 0, 15, 47]:
            res = plan([placed(p, x=i, angle=180 if i%3 else 0)])
            self.assertEqual(checker.check(res), check(inp, res))

    def test_cli_success_and_failure(self):
        inp, res = example_one()
        with tempfile.TemporaryDirectory() as tmp:
            p, q, c = (Path(tmp) / name for name in ("input.json", "output.json", "constraints.json"))
            p.write_text(json.dumps(inp), encoding="utf-8-sig")
            q.write_text(json.dumps(res))
            c.write_text(json.dumps([dict(marker_id=1, set_id=2, size="S", piece_id="R1", copy=0, angle=180)]))

            def run(*options):
                proc = subprocess.run([sys.executable, ROOT/"final_checker.py", p, q, *options],
                                      cwd=tmp, env={**os.environ, "OPENBLAS_NUM_THREADS": "1"},
                                      capture_output=True, text=True, timeout=20)
                score = json.loads(proc.stdout)
                self.assertEqual(proc.returncode, 0 if score["valid"] else 1)
                return score

            self.assertTrue(run("--rotation", "set", "--max-sets", "3", "--max-layers", "30",
                                "--max-length-mm", "184", "--constraints", c)["valid"])
            self.assertFalse(run("--rotation", "fixed")["valid"])
            res["markers"][0]["spreads"] = [1]
            q.write_text(json.dumps(res))
            self.assertTrue(run("--mix", '{"S": 2, "M": 1}')["valid"])
            self.assertFalse(run("--mix", '{"S": 3, "S": 2, "M": 1}')["valid"])
            q.write_text('{"markers": [], ' + json.dumps(res)[1:])
            self.assertFalse(run("--mix", '{"S": 2, "M": 1}')["valid"])
            q.write_text("{")
            self.assertFalse(run()["valid"])


if __name__ == "__main__":
    unittest.main()
