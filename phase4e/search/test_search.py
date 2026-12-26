"""Small deterministic cases with the real geometry checker and fake workers."""
import os
import time
from concurrent.futures import Future
from unittest import TestCase
from unittest.mock import Mock, patch

from phase3b.test_duet import MIX, poses, seeded
from solver.cutting.explore import Portfolio
from solver.cutting.focus import Focus
from solver.cutting.search4e import Adaptive


def portfolio(k="3", adapt="0", profile="finish"):
    p = seeded()
    p.s.search4 = profile
    p.s.accepted = [None] * 3  # gate only, no order publication in these cases
    with patch.dict(os.environ, IU_E_ARCHIVE=k, IU_E_ADAPT=adapt):
        p.focus = Focus(p)
    with patch("solver.cutting.explore.native_available", return_value=False):
        search = Portfolio(p.s)
    search.workers = [Mock(), Mock()]
    search.pool = Mock()
    p.focus.queue.append(MIX)
    p.focus.select(search)
    return p, search


def step(p, search, attempt, first, other, stall=3):
    done = Future()
    done.set_result(other)
    search.pool.submit.return_value = done
    search.workers[0].search.return_value = first
    for proposal in search.batch(p.items[MIX], attempt, p.cols[MIX].poses,
                                 seconds=.10, stall=stall, active=True):
        p.update(MIX, proposal)
    return search.pool.submit.call_args.args


class ArchiveTest(TestCase):
    def test_flags_and_unchanged_scratch(self):
        for k in ("0", "yes", "2", "9", ""):
            p, search = portfolio(k)
            self.assertIsNone(search.strategy)
        self.assertIsNone(portfolio("1", "1", None)[1].strategy)
        for k in (1, 3, 5, 8):
            p, search = portfolio(str(k))
            self.assertEqual(search.strategy.archive.k, k)
            self.assertIsNone(search.strategy.focus)
        p, search = portfolio("0", "1")
        self.assertIsNone(search.strategy.archive)
        step(p, search, 2, None, poses(27))
        step(p, search, 4, None, poses(26))
        self.assertEqual(step(p, search, 5, None, poses(24))[-1], poses(26))
        self.assertEqual(p.stats["revisits"], 1)
        self.assertEqual(p.stats["e_archive_reused"], 0)

    def test_overlap_and_capacity(self):
        p, search = portfolio("1")
        archive = search.strategy.archive
        initial = p.cols[MIX].poses
        # Swapping equal copies, with a small translation in the same
        # cell, must not make a nominally distinct layout.
        archive.collect(p, MIX, initial, [(list(reversed(poses(25.1))), 0, "peer")])
        self.assertEqual(p.stats["e_archive_near_incumbent"], 1)
        archive.collect(p, MIX, initial, [(poses(27), 0, "peer"), (poses(26.5), 0, "peer"),
                                          ([(0, 0, 180), (26, 0, 0)], 0, "peer")])
        self.assertEqual(p.stats["e_archive_peak"], 1)
        self.assertEqual(p.stats["e_archive_near_rival"], 1)
        self.assertEqual(archive.take(p, MIX).length, 36)
        self.assertIsNone(archive.take(p, MIX))
        self.assertEqual(p.lengths[MIX], 35)

    def test_reuse_only_under_pressure_and_credit_after_checker(self):
        p, search = portfolio("3", "1")
        step(p, search, 2, None, poses(27))
        self.assertEqual(p.stats["e_archive_from_population"], 1)
        self.assertEqual(step(p, search, 3, None, None, stall=2)[-1], poses(25))
        self.assertEqual(p.stats["e_archive_reused"], 0)
        self.assertEqual(step(p, search, 5, poses(24), poses(23))[-1], tuple(poses(27)))
        self.assertEqual(p.stats["e_archive_reused"], 1)
        self.assertEqual(p.stats["e_archive_productive"], 1)
        self.assertAlmostEqual(p.stats["e_archive_layer_mm"], 1.)
        self.assertAlmostEqual(p.stats["e_adapt_layer_mm"], 1.)
        self.assertEqual(p.lengths[MIX], 33)
        self.assertFalse(search.scratch)

    def test_age_and_invalid_result(self):
        p, search = portfolio()
        archive = search.strategy.archive
        archive.collect(p, MIX, p.cols[MIX].poses, [(poses(27), 4, "peer")])
        step(p, search, 3, None, poses(27))
        self.assertIsNone(archive.take(p, MIX))
        step(p, search, 4, None, poses(27))
        step(p, search, 5, None, poses(5))
        self.assertEqual(p.stats["invalid"], 1)
        self.assertEqual(p.stats["e_archive_productive"], 0)
        self.assertEqual(p.lengths[MIX], 35)

    def test_fresh_rival_can_win_over_a_slightly_shorter_one(self):
        p, search = portfolio()
        archive = search.strategy.archive
        fresh = [(0, 0, 180), (26.8, 0, 0)]
        archive.collect(p, MIX, p.cols[MIX].poses, [
            (poses(26.5), 2, "reuse"), (fresh, 0, "peer")])
        self.assertEqual(p.stats["e_archive_peak"], 2)
        self.assertEqual(archive.take(p, MIX).poses, tuple(fresh))
        self.assertEqual(p.stats["e_archive_nonbest"], 1)
        self.assertEqual(archive.take(p, MIX).poses, tuple(poses(26.5)))


class AdaptiveTest(TestCase):
    def test_duet_credit_only_if_native_wins(self):
        for strip_offset, expected in ((20, 0.), (24, 2.)):
            p, search = portfolio("0", "1")
            search.workers[0].search.return_value = poses(23)
            child = Mock()
            child.wait.return_value = child.poll.return_value = 0
            with (patch("solver.cutting.cooperate.os.set_blocking"),
                  patch("solver.cutting.cooperate._StripQueue") as queue,
                  patch.object(p.duet, "_refresh")):
                batches = iter([[], [(poses(strip_offset), "strip")]])

                def drain(*args):
                    batch = next(batches)
                    queue.return_value.eof = bool(batch)
                    return batch

                queue.return_value.drain.side_effect = drain
                queue.return_value.pending = b""
                self.assertTrue(p.duet._bounded(search, MIX, child, b"", time.monotonic()+2))
            self.assertEqual(p.stats["e_adapt_calls"], 1)
            self.assertEqual(p.stats["e_adapt_duet_14_layer_mm"], expected)

    def test_layers_per_second_limited_history_and_probe(self):
        p, _ = portfolio("0", "1")
        policy = Adaptive()
        proposal = poses(24)
        self.assertTrue(p.update(MIX, proposal))
        policy.record(p, MIX, 3, 35, proposal, 12, .1, "duet")
        policy.record(p, MIX, 2, 35, proposal, 14, .2, "duet")
        self.assertEqual(policy.choose(14, p.stats), 12)
        self.assertEqual(p.stats["e_adapt_changed"], 1)
        self.assertAlmostEqual(p.stats["e_adapt_duet_12_layer_mm"], 3.)
        for _ in range(7):
            policy.record(p, MIX, 1, 34, None, 12, .1, "duet")
        self.assertEqual(policy.choose(12, p.stats), 14)
        self.assertEqual(p.stats["e_adapt_probes"], 1)
        for _ in range(16):
            policy.record(p, MIX, 1, 34, None, 14, .1, "duet")
        policy.record(p, MIX, 1, 34, None, 12, .1, "duet")
        self.assertEqual(policy.choose(14, p.stats), 14)

    def test_no_credit_for_peer_or_invalid_native(self):
        p, search = portfolio("0", "1")
        step(p, search, 3, poses(5), poses(23))
        self.assertEqual(p.stats["e_adapt_calls"], 1)
        self.assertEqual(p.stats["e_adapt_productive"], 0)
        self.assertEqual(p.stats["e_adapt_layer_mm"], 0)
        self.assertEqual(p.lengths[MIX], 33)
