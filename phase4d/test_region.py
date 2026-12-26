"""Exercise both marker choices without launching a search."""
import os
from collections import Counter
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from solver.cutting.cooperate import Duet
from solver.cutting.focus import Focus


A, B = (1, 0, 0, 0), (0, 1, 0, 0)


def planner(flag="1"):
    p = SimpleNamespace(
        s=SimpleNamespace(accepted=[1, 2, 3]), order=SimpleNamespace(ideal=lambda m: 100.),
        target=(1, 1, 0, 0), stats=Counter(), rng=Mock(), stall=Counter(),
        items={A: range(5), B: range(5)}, warm=((A, 2), (B, 2)), lengths={A: 100., B: 100.},
    )
    with patch.dict(os.environ, IU_D_REGION=flag):
        p.focus = Focus(p)
    return p


class Selection(TestCase):
    def test_control_and_early_search(self):
        for flag, count in (("0", 3), ("1", 2)):
            p = planner(flag)
            p.s.accepted = p.s.accepted[:count]
            p.rng.choices.return_value = [A]
            self.assertEqual(p.focus.active(), A)
            p.rng.choices.assert_called_once()
            self.assertFalse(p.stats)

    def test_dry_marker_gets_less_time(self):
        p = planner()
        p.rng.random.return_value = .4
        for _ in range(6):
            p.focus.track(A, 100., .3)
        self.assertEqual(p.focus.active(), B)
        p.rng.random.assert_called_once()
        self.assertEqual(p.stats["region_focus_changed"], 1)
        p.lengths[B] = 99.
        p.focus.track(B, 100., .2)
        p.focus.track(B, 99., .3)
        self.assertEqual(p.stats["region_focus_trials"], 1)
        self.assertEqual(p.stats["region_focus_layer_mm"], 2.)

    def test_duet_deferral_and_eligibility(self):
        p = planner()
        duet = Duet(p)
        p.rng.random.return_value = .5
        self.assertEqual(duet.candidate(), (A, 2))
        self.assertEqual(duet.candidate(), (A, 2))
        self.assertEqual(p.focus.region.duet[A].dry, 0.)
        duet.spent[A] = 12.
        p.rng.random.side_effect = [.9, .2, .5]
        self.assertEqual(duet.candidate(), (B, 2))
        self.assertEqual(p.stats["region_duet_changed"], 1)
        p.items[B] = range(641)
        self.assertEqual(duet.candidate(), (A, 2))
        self.assertEqual(p.focus.region.duet[A].dry, 12.)
        self.assertEqual(p.stats["region_duet_picks"], 4)
