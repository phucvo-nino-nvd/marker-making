"""CPU-01 ordering tests with controlled native completions and the real checker."""
import unittest
from concurrent.futures import Future
from unittest.mock import Mock, patch

from solver.cutting.explore import Portfolio
from solver.cutting.planner import Planner
from solver.cutting.solver import Session, simple_marker


MIX = (1, 0, 0, 0)
ORDER = dict(W=10, order=dict(S=1), pieces=[
    dict(size="S", id="A", quantity=2, vertices=[[0, 0], [10, 0], [10, 10], [0, 10]])
])


def poses(offset):
    return [(0, 0, 0), (offset, 0, 0)]


class PairOrder(unittest.TestCase):
    def portfolio(self, first, peer, accepted=3, **flags):
        session = Session(dict(input=ORDER, **flags))
        self.items = session.order.items(MIX)
        for offset in (30, 28, 26)[:accepted]:
            trial = simple_marker(MIX, session.order, self.items, poses(offset))
            self.assertTrue(session.accept("seed", trial, (((MIX, 1),), 0, offset)))
        with patch("solver.cutting.explore.native_available", return_value=False):
            search = Portfolio(session)
        search.workers = [Mock(), Mock()]
        search.workers[0].search.return_value = first
        search.pool = Mock()
        task = Future()
        task.set_result(peer)
        search.pool.submit.return_value = task
        return search

    def test_only_opt_in_skips_dominated_audit(self):
        for flags, audits in (({}, 2), (dict(profile_pair=False), 2),
                              (dict(profile_pair=True), 1)):
            with self.subTest(flags=flags):
                search = self.portfolio(poses(15), poses(10), **flags)
                planner = Planner(search.s)
                planner.geometry(search, MIX)
                self.assertEqual(planner.lengths[MIX], 20)
                self.assertEqual(search.s.stats["layouts"], audits)
                self.assertEqual(search.s.stats["pair_swaps"], 2 - audits)

    def test_overlap_in_shorter_peer_keeps_valid_first(self):
        search = self.portfolio(poses(15), poses(4), profile_pair=True)
        planner = Planner(search.s)
        planner.geometry(search, MIX)
        self.assertEqual(search.s.stats["pair_swaps"], 1)
        self.assertEqual(search.s.stats["invalid"], 1)
        self.assertEqual(search.s.stats["layouts"], 2)
        self.assertEqual(planner.cols[MIX].poses, poses(15))
        self.assertEqual(search.s.accepted[0][2]["score"]["length_mm"], 25)

    def test_both_early_attempts_are_stable_on_ties(self):
        first = poses(15)
        for attempt in (0, 1):
            for peer in (poses(10), list(reversed(first)), poses(16), None):
                with self.subTest(attempt=attempt, peer=peer):
                    search = self.portfolio(first, peer, profile_pair=True)
                    expected = [first, peer] if peer else [first]
                    if peer == poses(10):
                        expected.reverse()
                    self.assertEqual(list(search.batch(self.items, attempt)), expected)
                    self.assertEqual(search.s.stats["pair_ready"], 1)
                    self.assertEqual(search.s.stats["pair_waits"], 0)
        search = self.portfolio(None, poses(10), profile_pair=True)
        self.assertEqual(list(search.batch(self.items)), [poses(10)])

    def test_stream_unchanged_before_three_or_outside_early_orders(self):
        for reason in ("early", "marker", "edit", "later"):
            with self.subTest(reason=reason):
                search = self.portfolio(poses(15), poses(10), profile_pair=True,
                                        accepted=2 if reason == "early" else 3)
                search.s.single = reason == "marker"
                search.s.initial = {} if reason == "edit" else None
                rows = list(search.batch(self.items, 3 if reason == "later" else 0))
                self.assertEqual(rows, [poses(15), poses(10)])
                self.assertEqual(search.s.stats["pair_opportunities"], 0)

    def test_slow_peer_never_blocks_first_beyond_lookahead(self):
        for reason in ("timeout", "deadline", "stop", "dominated"):
            with self.subTest(reason=reason):
                search = self.portfolio(poses(15), poses(10), profile_pair=True)
                task = Mock(spec=Future)
                task.done.return_value = False
                task.result.return_value = poses(10)
                search.pool.submit.return_value = task
                search.s.left = lambda: .012 if reason == "deadline" else 1.
                search.s.stop = lambda: reason == "stop"
                initial = poses(12) if reason == "dominated" else None
                stream = search.batch(self.items, initial=initial)
                with patch("solver.cutting.explore.wait", return_value=(set(), {task})) as wait:
                    self.assertEqual(next(stream), poses(15))
                    task.result.assert_not_called()
                    if reason == "timeout":
                        wait.assert_called_once_with((task,), timeout=.002)
                        self.assertEqual(search.s.stats["pair_timeouts"], 1)
                    else:
                        wait.assert_not_called()
                    self.assertEqual(list(stream), [poses(10)])

    def test_peer_finishes_during_lookahead(self):
        search = self.portfolio(poses(15), None, profile_pair=True)
        task = Future()
        search.pool.submit.return_value = task

        def complete(tasks, timeout):
            task.set_result(poses(10))
            return {task}, set()

        with patch("solver.cutting.explore.wait", side_effect=complete):
            self.assertEqual(list(search.batch(self.items)), [poses(10), poses(15)])
        self.assertEqual(search.s.stats["pair_waits"], 1)
        self.assertIn("pair_wait_us", search.s.stats)
        self.assertEqual(search.s.stats["pair_timeouts"], 0)

    def test_worker_error_surfaces_after_first(self):
        search = self.portfolio(poses(15), None, profile_pair=True)
        task = Future()
        task.set_exception(RuntimeError("worker"))
        search.pool.submit.return_value = task
        stream = search.batch(self.items)
        self.assertEqual(next(stream), poses(15))
        with self.assertRaisesRegex(RuntimeError, "worker"):
            next(stream)


if __name__ == "__main__":
    unittest.main()
