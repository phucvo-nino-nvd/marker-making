"""CPU-06. Use a controlled clock and checked plans, no native jobs."""
from unittest import TestCase
from unittest.mock import Mock, patch

from solver.cutting.planner import Planner
from solver.cutting.solver import Session


MIX = (1, 0, 0, 0)
ORDER = dict(W=10, order=dict(S=4), pieces=[
    dict(size="S", id="a", quantity=2, vertices=[[0, 0], [10, 0], [10, 10], [0, 10]])
])


def seeded():
    s = Session(dict(input=ORDER, profile_duet=True, profile_check=True, seconds=30))
    s.profile_schedule = True
    p = Planner(s)
    p.items[MIX] = p.order.items(MIX)
    assert p.update(MIX, [(0, 0, 0), (30, 0, 0)])
    p.refresh(integer=True)
    p.alternatives()
    assert len(s.accepted) == 3
    return p


class ScheduleTest(TestCase):
    def test_only_verified_layered_improvement_counts(self):
        p = seeded()
        p.s.elapsed = Mock(return_value=1.)
        p.schedule.sample("focus")
        self.assertTrue(p.update(MIX, [(0, 0, 0), (27, 0, 0)]))
        p.s.elapsed.return_value = 2.
        p.schedule.sample("focus")
        self.assertEqual(p.stats["sched_focus_saved_mm"], 0)
        p.refresh()
        p.s.elapsed.return_value = 3.
        p.schedule.begin(10.)
        self.assertEqual(p.stats["sched_focus_saved_mm"], 3 * 4)
        self.assertEqual(p.stats["sched_focus_s"], 2.)

    def test_stalled_duet_yields_only_after_protected_interval(self):
        p = seeded()
        p.s.elapsed = Mock(return_value=12.)
        p.schedule.sample("focus")
        self.assertTrue(p.update(MIX, [(0, 0, 0), (20, 0, 0)]))
        p.refresh()
        p.s.elapsed.return_value = 18.
        p.schedule.begin(10.)
        p.s.elapsed.return_value = 24.
        self.assertFalse(p.schedule.yield_to_focus())
        p.s.elapsed.return_value = 24.6
        self.assertTrue(p.schedule.yield_to_focus())
        self.assertEqual(p.schedule.finish(), .88)
        self.assertEqual(p.stats["sched_switches"], 1)

    def test_late_jump_keeps_duet(self):
        p = seeded()
        p.s.elapsed = Mock(return_value=12.)
        p.schedule.sample("focus")
        self.assertTrue(p.update(MIX, [(0, 0, 0), (29, 0, 0)]))
        p.refresh()
        p.s.elapsed.return_value = 18.
        p.schedule.begin(10.)
        p.s.elapsed.return_value = 24.
        self.assertFalse(p.schedule.yield_to_focus())
        self.assertTrue(p.update(MIX, [(0, 0, 0), (18, 0, 0)]))
        p.refresh()
        p.s.elapsed.return_value = 24.6
        self.assertFalse(p.schedule.yield_to_focus())
        self.assertEqual(p.schedule.finish(), .45)
        self.assertEqual(p.stats["sched_duet_saved_mm"], 44.)

    def test_refresh_or_report_pending_only_for_new_layouts(self):
        p = seeded()
        p.s.left = lambda: .02
        p._finish()
        self.assertEqual(p.stats["sched_final_current"], 1)
        p.s.left = lambda: 1.
        self.assertTrue(p.update(MIX, [(0, 0, 0), (22, 0, 0)]))
        p.s.left = lambda: .02
        p._finish()
        self.assertEqual(p.stats["sched_final_pending"], 1)
        p.s.left = lambda: .35
        p._finish()
        self.assertEqual(p.stats["sched_final_refresh"], 1)
        self.assertEqual(p.stats["sched_final_saved_mm"], 32.)
        self.assertEqual(len(p.s.accepted), 3)
        for _, _, row in p.s.accepted:
            self.assertTrue(p.s.check(row["result"], None)["valid"])

    def test_round_reserves_tail_and_short_round_is_deferred(self):
        p = seeded()
        p.s.elapsed = lambda: 18.
        p.stats["plan_emit_max_s"] = .3
        p.duet.next_row = 40.
        with patch("solver.cutting.cooperate.strip.available", return_value=True), \
             patch.object(p.duet, "candidate", return_value=(MIX, 4)), \
             patch.object(p.duet, "play", return_value=True) as play:
            p.s.left = lambda: 5.1
            p.duet.advance(Mock())
            play.assert_not_called()
            p.s.left = lambda: 8.
            p.duet.advance(Mock())
            self.assertAlmostEqual(play.call_args.args[2], 8. - p._tail())
            self.assertGreater(p._tail(), .45)
            self.assertEqual(p.stats["sched_rounds"], 1)
