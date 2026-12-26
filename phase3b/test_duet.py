"""CPU-03 queue bounds and deadline tests. No native library or GPU required."""
from collections import Counter
import os
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch

import orjson

from solver.cutting.cooperate import _StripQueue
from solver.cutting.planner import Planner
from solver.cutting.solver import Session


MIX = (1, 0, 0, 0)
ORDER = dict(W=10, order=dict(S=1), pieces=[
    dict(size="S", id="A", quantity=2, vertices=[[0, 0], [10, 0], [10, 10], [0, 10]])
])


def poses(offset):
    return [(0, 0, 0), (offset, 0, 0)]


def seeded():
    p = Planner(Session(dict(input=ORDER, profile_duet=True)))
    p.items[MIX] = p.order.items(MIX)
    assert p.update(MIX, poses(25))
    p.refresh()
    return p


class DuetTest(unittest.TestCase):
    def test_literal_opt_in(self):
        for flag in (None, False, 1, "true", True):
            req = dict(input=ORDER)
            if flag is not None:
                req["profile_duet"] = flag
            self.assertIs(Planner(Session(req)).duet.profile, flag is True)

    def test_shortest_rejected_falls_back_before_dominated(self):
        p = seeded()
        p.duet._ranked(MIX, [(poses(20), "strip"), (poses(5), "strip"),
                             (poses(10), "native")], time.monotonic()+3)
        self.assertEqual(p.stats["duet_fallback"], 1)
        self.assertEqual(p.stats["invalid"], 1)
        self.assertEqual(p.stats["duet_dominated"], 1)
        self.assertEqual(p.stats["duet_native"], 1)
        self.assertEqual(p.s.accepted[0][2]["score"]["length_mm"], 20)
        self.assertGreaterEqual(p.stats["duet_accept_s"], p.stats["duet_refresh_s"])

    def test_estimated_cost_prevents_late_checker_or_refresh(self):
        p = seeded()
        p.stats["duet_accept_max_s"] = p.stats["duet_refresh_max_s"] = 1.
        with patch.object(p, "update") as update, patch.object(p, "refresh") as refresh:
            until = time.monotonic()+.8
            p.duet._ranked(MIX, [(poses(10), "strip")], until)
            p.duet._refresh(until=until)
            update.assert_not_called()
            refresh.assert_not_called()
        self.assertEqual(p.stats["duet_accept_clipped"], 1)
        self.assertEqual(p.stats["duet_refresh_clipped"], 1)
        self.assertEqual(p.s.accepted[0][2]["score"]["length_mm"], 35)

    def test_queue_handles_fragmented_frames_and_continuous_writer(self):
        stats = Counter()
        queue = _StripQueue(2, stats)
        line = orjson.dumps(dict(poses=poses(10))) + b"\n"
        with patch("os.read", side_effect=[b"bad\n" + line[:8], BlockingIOError()]):
            self.assertFalse(queue.drain(0, time.monotonic()+1, lambda: False))
        self.assertEqual(stats["duet_format"], 1)
        with patch("os.read", return_value=line[8:] + line * 40):
            batch = queue.drain(0, time.monotonic()+1, lambda: False)
        self.assertTrue(0 < len(batch) <= 32)
        self.assertEqual(batch[0], (poses(10), "strip"))
        self.assertEqual(stats["duet_queue_limit"], 1)
        with patch("os.read", return_value=b""):
            while not queue.eof:
                batch.extend(queue.drain(0, time.monotonic()+1, lambda: False))
        self.assertEqual(len(batch), 41)
        self.assertFalse(queue.pending)
        with patch("os.read", return_value=b"x"*65536):
            with self.assertRaises(OSError):
                _StripQueue(2, stats).drain(0, time.monotonic()+1, lambda: False)

    def test_expired_or_stopped_never_starts_child(self):
        p = seeded()
        with patch("subprocess.Popen") as popen:
            self.assertTrue(p.duet.play(Mock(), MIX, 0))
            p.s.stop = lambda: True
            self.assertTrue(p.duet.play(Mock(), MIX, 1))
            popen.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "POSIX nonblocking pipes")
    def test_child_that_never_reads_is_killed_and_reaped(self):
        p = seeded()
        search = Mock(workers=[Mock()])
        start = time.monotonic()
        with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(4)"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
            self.assertTrue(p.duet._bounded(search, MIX, child, b"x" * (1 << 20), start+.2))
            self.assertIsNotNone(child.returncode)
            self.assertTrue(child.stdin.closed and child.stdout.closed)
        self.assertLess(time.monotonic()-start, 1.)
        self.assertEqual(p.stats["duet_killed"], 1)
        self.assertEqual(p.stats["duet_reaped"], 1)
        self.assertEqual(p.stats["duet_clipped"], 1)
        search.workers[0].search.assert_not_called()


if __name__ == "__main__":
    unittest.main()
