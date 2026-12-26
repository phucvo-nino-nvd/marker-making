"""Check eligibility, clock boundaries and paired scoring independently of native speed."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from phase3c import flags
from phase3c.test_schedule import ORDER
from phase4a.audit import collect_counts, group
from solver.cutting.planner import Planner
from solver.cutting.solver import Session


def request(**overrides):
    return dict(dict(input=ORDER, seconds=180, search4="compact", **flags("overlap")), **overrides)


class ControllerTest(TestCase):
    def test_control_is_unchanged(self):
        ref = Session(request(search4=None), start=5)
        self.assertIsNone(Planner(ref).research)
        self.assertAlmostEqual(ref.deadline, 184.45)
        for seconds, reserve in ((60,1.38), (180,2.70), (600,3.00)):
            s = Session(request(seconds=seconds), start=5)
            self.assertAlmostEqual(s.deadline, 5+seconds-reserve)

    def test_requires_eligible_mode(self):
        for flags_ in [dict(search4=mode) for mode in ("", [], True, "overlap")] + [
            dict(device="gpu"), dict(task="marker"), dict(seconds=601),
            dict(profile_check=False), dict(profile_overlap=False), dict(profile_schedule=True),
            dict(profile_pair=False), dict(profile_duet=False)
        ]:
            with self.subTest(flags=flags_), self.assertRaises(ValueError):
                Session(request(**flags_))

    def test_reserve_only_has_no_search_operator(self):
        s = Session(request(search4="reserve"), start=5)
        c = Planner(s).research
        self.assertAlmostEqual(s.deadline, 182.3)
        self.assertEqual(c.ops, [])
        self.assertIsNone(c.joint)
        self.assertIsNone(c.finisher)
        self.assertFalse(c.closing(None))
        self.assertIsNone(c.select())
        c.after(None, None)

    def test_old_library_is_rejected_only_for_new_native_modes(self):
        with patch("solver.cutting.native.library",return_value=object()):
            with self.assertRaisesRegex(RuntimeError,"Rebuild"):
                Planner(Session(request()))
            self.assertIsNotNone(Planner(Session(request(search4="joint"))).research)

    def test_guard_and_cooldown(self):
        s = Session(request())
        p = Planner(s)
        op = Mock()
        p.research.ops = [("compact", op)]
        search = SimpleNamespace(workers=[Mock(),Mock()])
        s.left = Mock(return_value=80.)
        s.elapsed = Mock(return_value=3.5)
        p.warm = [(1,0,0,0)]
        item = (None, None, {"score":{"length_mm":10.}})
        s.accepted = [item]*2
        p.research.after(search, None)
        s.accepted.append(item)
        p.research.after(SimpleNamespace(workers=[]), None)
        s.left.return_value = .95
        p.research.after(search, None)
        op.step.assert_not_called()
        s.left.return_value = 80.
        p.research.after(search, None)
        p.research.after(search, None)
        op.step.assert_called_once_with(search,.48)
        self.assertEqual(p.stats["extra_compact_calls"],1)

    def test_finish_respects_tail_and_resumes_if_exhausted(self):
        s = Session(request(search4="finish"))
        p = Planner(s)
        c = p.research
        self.assertEqual(c.ops, [])
        self.assertEqual(c.finish_window, 6.)
        self.assertAlmostEqual(Planner(Session(request(search4="finish",seconds=30))).research.finish_window,2.4)
        c.finisher = Mock()
        s.left = Mock(return_value=6.1)
        p.warm = [((1,0,0,0),4)]
        item = (None, None, {"score":{"length_mm":10.}})
        s.accepted = [item]*3
        self.assertFalse(c.closing(None))
        s.left.return_value = .20
        self.assertFalse(c.closing(None))
        s.left.return_value = 4.
        s.accepted.pop()
        self.assertFalse(c.closing(None))
        c.finisher.step.assert_not_called()
        s.accepted.append(item)
        c.finisher.step.side_effect = lambda *_: p.stats.update(duo_calls=1)
        self.assertTrue(c.closing(None))
        c.finisher.step.assert_called_once_with(None,.48)
        c.finisher.step.side_effect = None
        self.assertFalse(c.closing(None))
        self.assertEqual(c.finish_window,0.)
        self.assertFalse(c.closing(None))
        self.assertEqual(c.finisher.step.call_count,2)

    def test_area_weighted_sum_and_peak(self):
        def row(width, length, peak):
            return dict(length_m=length,area_mm2=1000,fabric_mm2=width*length*1000,
                        delta90_m2=0,verified=3,on_time=True,exit=1,last=.5,
                        alns_refresh_max_s=peak,alns_calls=1)
        base = [row(2,1,.10), row(1,3,.20)]
        trial = [row(2,1.4,.15), row(1,2.5,.25)]
        self.assertAlmostEqual(group(base)["u"],40)
        self.assertLess(group(trial)["length_m"],group(base)["length_m"])
        self.assertLess(group(trial)["u"],group(base)["u"])
        self.assertEqual(collect_counts(trial),dict(alns_calls=2,alns_refresh_max_s=.25))
