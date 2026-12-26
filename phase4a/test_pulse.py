"""Control-flow checks for short chain compaction during Duet."""
from time import monotonic
from unittest import TestCase

from phase3b.test_duet import MIX, poses, seeded
from phase3c import flags
from solver.cutting.planner import Planner
from solver.cutting.search4 import Plateau
from solver.cutting.solver import Session
from phase3b.test_duet import ORDER


class PulseTest(TestCase):
    def test_spacing_and_retry_limit(self):
        p = Plateau(100.,0)
        self.assertFalse(p.choose(1,100.,.64,.17))
        self.assertFalse(p.choose(6,100.,1.,.17))
        self.assertFalse(p.choose(7,100.,1.,.05))
        self.assertTrue(p.choose(8,100.,1.,.17))
        self.assertFalse(p.choose(9,100.,1.4,.17))
        self.assertTrue(p.choose(17,100.,2.25,.17))
        self.assertTrue(p.choose(25,100.,3.5,.17))
        self.assertFalse(p.choose(35,99.995,5.,.17))
        self.assertFalse(p.choose(38,99.975,6.,.17))
        self.assertTrue(p.choose(43,99.975,6.7,.17))

    def test_native_bound_and_direct_opt_in(self):
        for mode in ("pulse","reserve","finish"):
            p = Planner(Session(dict(input=ORDER, search4=mode, **flags("overlap"))))
            p.items[MIX] = p.order.items(MIX)
            p.lengths[MIX] = 35.
            self.assertEqual(p.research.plateau(MIX) is not None,mode=="pulse")
            p.items[MIX] *= 129
            self.assertIsNone(p.research.plateau(MIX))

    def test_rejected_shorter_proposal_still_checks_valid_fallback(self):
        p = seeded()
        p.duet._ranked(MIX,[(poses(3),"pulse"),(poses(12),"strip")],monotonic()+2)
        self.assertEqual(p.stats["extra_pulse_accepted"],0)
        self.assertEqual(p.stats["duet_strip"],1)
        self.assertEqual(p.stats["invalid"],1)
        p.duet._ranked(MIX,[(poses(10),"pulse")],monotonic()+2)
        self.assertEqual(p.stats["extra_pulse_accepted"],1)
        self.assertAlmostEqual(p.stats["extra_pulse_mm"],2)
        self.assertAlmostEqual(p.s.accepted[0][2]["score"]["length_mm"],20)
