"""Synchronous work must yield a valid triple before deadline guards engage."""
from concurrent.futures import Future
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch,Mock

from solver.cutting.explore import Portfolio
from solver.cutting.planner import Planner
from solver.cutting.solver import Session
from phase3a.test_pair import MIX, ORDER, poses


class Budget(TestCase):
    def test_overlapping_atomic_output_paths(self):
        from phase3b import order
        with TemporaryDirectory() as folder:
            report=Path(folder)/"answer.json"
            argv=["phase3b.order","input.json",str(report)+".part","--report",str(report)]
            with patch("sys.argv",argv),redirect_stderr(StringIO()),self.assertRaises(SystemExit):
                order.main()
            self.assertEqual(list(Path(folder).iterdir()),[])

    def test_long_order_cannot_reenable_short_clock(self):
        from solver.cutting.planner import plan
        s=Session(dict(input=ORDER,seconds=601,profile_duet=True))
        flags=[]
        with patch.object(Planner,"run",lambda p: flags.append(p.s.profile_duet)):
            plan(s)
        self.assertEqual(flags,[False,False])

    def test_end_guard_only_after_three_valid_candidates(self):
        s=Session(dict(input=ORDER,profile_check=True,profile_duet=True))
        p=Planner(s)
        p.items[MIX]=s.order.items(MIX)
        s.left=lambda: .001
        key=((MIX,1),)
        for offset in (19,18,17):
            self.assertTrue(p.update(MIX,poses(offset)))
            self.assertTrue(p.emit(key,"test",alt=p.cols[MIX]))
        self.assertEqual(len(s.accepted),3)
        self.assertTrue(p._near_limit())
        with patch.object(s.checker,"check",side_effect=AssertionError("late check")):
            self.assertFalse(p.update(MIX,poses(10)))
        self.assertEqual(s.stats["marker_clipped"],1)
        self.assertEqual(p.lengths[MIX],27)
        s.left=lambda: 1.
        self.assertTrue(p.update(MIX,poses(10)))

    def test_cold_start_alignment(self):
        for flag in (True,False):
            s=Session(dict(input=ORDER,seconds=30,profile_duet=flag),start=400.)
            self.assertAlmostEqual(s.deadline,429.45 if flag else 430.)
        for overrides in (dict(task="marker"),dict(seconds=601),dict(profile_duet="yes")):
            req=dict(input=ORDER,seconds=30,profile_duet=True)
            req.update(overrides)
            s=Session(req)
            self.assertFalse(s.profile_duet)

    def test_bounded_wait_uses_recent_cost(self):
        s=Session(dict(input=ORDER,profile_pair=True,profile_check=True))
        with patch("solver.cutting.explore.native_available",return_value=False):
            pf=Portfolio(s)
        pending=Mock(spec=Future)
        pending.done.return_value=False
        for dt,left,want in [(.0001,1.,.002),(.035,1.,.007),(.2,1.,.012),(.2,.20,.002)]:
            s.left=lambda: left
            s.stats["marker_check_ema_s"]=dt
            with patch("solver.cutting.explore.wait",return_value=(set(),{pending})) as wait:
                self.assertIsNone(pf._shorter_peer(s.order.items(MIX),poses(15),pending,None))
                self.assertAlmostEqual(wait.call_args.kwargs["timeout"],want)
            pending.result.assert_not_called()
