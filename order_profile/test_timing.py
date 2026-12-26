"""Deterministic accounting checks. No solver dependencies or data required."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from order_profile import timing


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.t = timing.Timings()
        self.seconds = 0
        clock = patch.object(timing, "perf_counter_ns", lambda: self.seconds * 10**9)
        clock.start()
        self.addCleanup(clock.stop)

    def test_yields_send_throw_and_close(self):
        def source():
            self.assertEqual(self.t.current(), ["Portfolio.batch"])
            self.seconds += 1
            try:
                received = yield "start"
                self.seconds += received
                yield "ready"
            except ValueError:
                self.seconds += 3
                yield "handled"
            finally:
                self.seconds += 4

        stream = timing._Batch(self.t, source())
        self.assertEqual(next(stream), "start")
        self.assertEqual(self.t.current(), [])
        self.seconds += 100
        self.assertEqual(stream.send(2), "ready")
        self.assertEqual(stream.throw(ValueError), "handled")
        self.seconds += 100
        stream.close()
        self.assertEqual(self.t.report()["main"]["Portfolio.batch"],
                         dict(count=1, inclusive_s=10, exclusive_s=10, max_s=10))

    def test_nested_snapshot_during_worker_and_exception(self):
        def worker():
            self.seconds += 3
            self.assertEqual(self.t.current(), ["worker"])
            return self.t.report()

        def inner():
            with ThreadPoolExecutor(1) as pool:
                snap = pool.submit(self.t._call, "worker", worker, (), {}).result()
            self.assertEqual(snap["workers"]["worker"]["exclusive_s"], 3)
            self.assertEqual(snap["main"]["outer"]["exclusive_s"], 1)
            self.assertEqual(snap["main"]["inner"]["exclusive_s"], 3)
            self.seconds += 2
            raise ValueError("propagate")

        def outer():
            self.seconds += 1
            self.t._call("inner", inner, (), {})

        with self.assertRaisesRegex(ValueError, "propagate"):
            self.t._call("outer", outer, (), {})
        self.assertEqual(self.t.current(), [])
        rows = self.t.report()["main"]
        self.assertEqual(rows["outer"]["inclusive_s"], 6)
        self.assertEqual(rows["inner"]["exclusive_s"], 5)
        self.assertEqual(rows["outer"]["exclusive_s"], 1)
