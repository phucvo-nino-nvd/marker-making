"""Opt-in end-to-end smoke. Use IU_ORDER_NEST_BIN=/absolute/path/to/nest."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


@unittest.skipUnless(os.environ.get("IU_ORDER_NEST_BIN"), "set IU_ORDER_NEST_BIN to an order build")
class Pipeline(unittest.TestCase):
    def test_one_real_lane_milp_and_final_check(self):
        with patch.dict(os.environ):
            import bench
        from old.perf.gap import require_gap
        binary = Path(os.environ["IU_ORDER_NEST_BIN"])
        require_gap(binary, 0)

        # Limit scheduling only. Run the real Rust process, conversion, MILP and final validation.
        order = dict(W=110, order={"S": 3}, pieces=[
            dict(size="S", id="front", quantity=1, vertices=[[0, 0], [80, 0], [80, 90], [0, 90]])])
        cpu = min(os.sched_getaffinity(0))
        results = []
        for fast in ("0", "1"):
            with (TemporaryDirectory() as tmp, patch.object(bench, "home", Path(tmp)),
                  patch.object(bench, "binary", binary),
                  patch.dict(os.environ, IU_FAST_CHECK=fast, IU_C_RUST=fast,
                             IU_C_ROT_CACHE=fast, IU_ORDER_TIMINGS=fast),
                  patch.object(bench, "ThreadPoolExecutor") as pool,
                  patch.object(bench, "clock", side_effect=[0, 0, 0, 0, 85, 86])):
                pool.return_value.__enter__.return_value.map.side_effect = lambda lane, _: [lane(0)]
                inp = Path(tmp) / "one.json"
                bench.save(inp, order)
                report = bench.solve(inp, [cpu])
                self.assertEqual(report["candidates"], 1)
                self.assertEqual("timings" in report, fast == "1")
                if fast == "1":
                    timing = report["timings"]
                    self.assertGreaterEqual(timing["search_wall_s"], timing["lanes"][0]["subprocess_s"])
                    self.assertEqual(timing["lanes"][0]["valid_candidates"], 1)
                    self.assertEqual(timing["lanes"][0]["trials"], 1)
                result = bench.read(Path(tmp) / "one/result.json")
                score = bench.Checker(order, cache=False).check(result)
                self.assertTrue(score["valid"], score["errors"])
                self.assertEqual(score["products"], 3)
                results.append(result)
        self.assertEqual(*results)


if __name__ == "__main__":
    unittest.main()
