"""Differential checks for CPU-05/06 without a native search or a GPU."""
from collections import Counter
from copy import deepcopy
from itertools import product
from pathlib import Path
import unittest
from unittest.mock import patch

from solver.cutting import checker
from solver.cutting.planner import Planner
from solver.cutting.solver import Session, simple_marker


BASE = dict(profile_pair=True, profile_check=True, profile_duet=True)
ALL = dict(BASE, profile_overlap=True, profile_schedule=True)
MIX = (1, 0, 0, 0)
ORDER = dict(W=10, order=dict(S=1), pieces=[
    dict(size="S", id="elbow", quantity=1,
         vertices=[[0, 0], [10, 0], [10, 2], [2, 2], [2, 10], [0, 10]]),
    dict(size="S", id="bar", quantity=1, vertices=[[0, 0], [3, 0], [3, 1], [0, 1]]),
    dict(size="S", id="tail", quantity=1, vertices=[[0, 0], [1, 0], [0, 1]]),
])


def reference_checker():
    # The benchmark checkout has the SHA-pinned original. In a source-only
    # checkout use the uncached 3B path with overlap reuse disabled.
    path = Path(__file__).resolve().parents[1] / "original" / "checker.py"
    if not path.is_file():
        return checker.Checker
    from order_profile import verify
    from phase3b.review import use_reference
    with patch.object(verify, "checker"):
        use_reference(path)
        return verify.checker.Checker


def poses(bar, tail, angle=0):
    return [(0, 0, angle), (bar, 4, 0), (tail, 0, 0)]


class IndependentGeometry(unittest.TestCase):
    def setUp(self):
        self.ref = reference_checker()(ORDER, cache=False)
        self.tested = checker.Checker(ORDER, cache_capacity=1)
        self.stats = Counter()
        self.tested.enable_overlap_reuse(self.stats)
        self.order = Session(dict(input=ORDER)).order

    def layout(self, bar=1.99, tail=12, angle=0):
        return simple_marker(MIX, self.order, self.order.items(MIX), poses(bar, tail, angle))

    def compare(self, layout, valid, **settings):
        expected = self.ref.check(layout, **settings)
        self.assertIs(expected["valid"], valid, expected)
        self.assertEqual(self.tested.check(layout, **settings), expected)

    def test_same_bounds_and_mutable_lists_cross_tolerance(self):
        # Only the inner edge of the L moves. Both bounding boxes, IDs,
        # winding, and angles stay identical. The bar starts at x=1.99.
        layout = self.layout()
        elbow = layout["placements"][0]["vertices"]
        for i, delta in enumerate((0., 1e-6, -1e-6, 0., 1e-6, 0.)):
            with self.subTest(i=i, delta=delta):
                elbow[3][0] = elbow[4][0] = 2 + delta
                # Change a distant piece so whole-marker hits cannot hide
                # an incorrect decision about the unchanged pair.
                for point in layout["placements"][2]["vertices"]:
                    point[0] += 1
                self.compare(layout, delta <= 0)

    def test_early_clearance_then_recheck_after_move(self):
        # The bar intersects the concave edge by less than the 1e-7 mm
        # test translation. Follow it by a deeper overlap on the same pair.
        for x, valid in ((2 - 5e-8, True), (1.989999, False), (1.99, True)):
            self.compare(self.layout(x), valid)
        self.assertGreater(self.stats["overlap_early"], 0)
        self.assertGreater(self.stats["overlap_fallback"], 0)

    def test_half_turn_same_box_and_changed_pair_order(self):
        for i, angle in enumerate((0, 180, 0, 180, 180, 0)):
            with self.subTest(i=i, angle=angle):
                layout = self.layout(6, 12 + i, angle)
                if i % 3:
                    layout["placements"].reverse()
                self.compare(layout, angle == 0)

    def test_fresh_settings_and_input_validation_on_warm_geometry(self):
        layout = self.layout()
        self.compare(layout, True)
        lock = dict(marker_id=1, set_id=1, size="S", piece_id="bar",
                    copy=0, angle=0, x=2., y=4)
        self.compare(layout, True, constraints=[lock], limits=dict(max_length_mm=12.99))
        for settings in (dict(constraints=[dict(lock, x=2.000001)]),
                         dict(constraints=[dict(lock, angle=180)]),
                         dict(limits=dict(max_length_mm=12.989999)),
                         dict(limits=dict(max_sets=True)), dict(mix=dict(S=2)),
                         dict(rotation="invalid"), dict(elapsed_s=float("nan"))):
            with self.subTest(settings=settings):
                self.compare(layout, False, **settings)
        for value in (False, "0", float("inf"), float("nan")):
            with self.subTest(value=value):
                bad = deepcopy(layout)
                bad["placements"][0]["vertices"][0][0] = value
                self.compare(bad, False)
        self.compare(layout, True, elapsed_s=12.5)


class IndependentSession(unittest.TestCase):
    def flags(self, flags, overlap, schedule):
        session = Session(dict(input=ORDER, **flags))
        self.assertIs(session.profile_overlap, overlap)
        self.assertIs(session.profile_schedule, schedule)
        self.assertIs(session.checker._overlap_reuse is not None, overlap)
        self.assertIs(Planner(session).schedule is not None, schedule)

    def test_gate_requires_cpu_cold_order_and_literal_flags(self):
        self.flags({}, False, False)
        self.flags(BASE, False, False)
        self.flags(dict(ALL, seconds=600), True, True)
        for extra in (dict(seconds=600.0001), dict(device="gpu"), dict(task="marker"),
                      dict(initial={}, target_marker=1)):
            with self.subTest(extra=extra):
                self.flags(dict(ALL, **extra), False, False)
        for key in ALL:
            for value in (None, False, 1, "true"):
                flags = dict(ALL)
                if value is None:
                    del flags[key]
                else:
                    flags[key] = value
                with self.subTest(key=key, value=value):
                    self.flags(flags, key == "profile_schedule", key == "profile_overlap")

    def test_invalid_request_still_rejected_before_optimization(self):
        for fields in (dict(seconds=0), dict(seconds=True), dict(seconds=float("inf")),
                       dict(device="unknown"), dict(initial={}), dict(target_marker=1),
                       dict(limits=dict(max_layers=1.5)), dict(rotation="unknown")):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                Session(dict(input=ORDER, **ALL, **fields))

    def test_identical_fixed_proposals_match_3b_and_uncached_scores(self):
        order = dict(ORDER, order=dict(S=5))
        limits = dict(max_layers=3)
        ref = reference_checker()(order, cache=False)
        baseline = None
        for overlap, schedule in product((False, True), repeat=2):
            with self.subTest(overlap=overlap, schedule=schedule):
                published = []
                session = Session(dict(input=order, limits=limits, **BASE,
                                       profile_overlap=overlap, profile_schedule=schedule),
                                  publish=published.append)
                planner = Planner(session)
                planner.items[MIX] = session.order.items(MIX)
                self.assertTrue(planner.update(MIX, poses(1.99, 15)))
                planner.refresh()
                planner.alternatives()
                self.assertEqual(len(session.accepted), 3)
                self.assertFalse(planner.update(MIX, poses(1.989999, 14)))
                self.assertEqual(session.stats["invalid"], 1)
                self.assertTrue(planner.update(MIX, poses(1.990001, 13)))
                planner.refresh()
                self.assertEqual(len(published), 4)
                history = []
                for response in published:
                    choices = response["candidates"]
                    history.append([row["result"] for row in choices])
                    for row in choices:
                        score = ref.check(row["result"], limits=limits)
                        self.assertTrue(score["valid"], score)
                        self.assertEqual(dict(row["score"], elapsed_s=0.), score)
                if baseline is None:
                    baseline = history
                self.assertEqual(history, baseline)


if __name__ == "__main__":
    unittest.main()
