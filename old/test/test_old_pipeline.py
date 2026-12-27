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
            import bench11
        from perf.gap import require_gap
        binary = Path(os.environ["IU_ORDER_NEST_BIN"])
        require_gap(binary, 0)

        # Limit scheduling only. Run the real Rust process, conversion, MILP and final validation.
        order = dict(W=110, order={"S": 3}, pieces=[
            dict(size="S", id="front", quantity=1, vertices=[[0, 0], [80, 0], [80, 90], [0, 90]])])
        cpu = min(os.sched_getaffinity(0))
        results = []
        for fast in ("0", "1"):
            with (TemporaryDirectory() as tmp, patch.object(bench11, "home", Path(tmp)),
                  patch.object(bench11, "binary", binary),
                  patch.dict(os.environ, IU_FAST_CHECK=fast, IU_C_RUST=fast),
                  patch.object(bench11, "ThreadPoolExecutor") as pool,
                  patch.object(bench11, "clock", side_effect=[0, 0, 0, 0, 85, 86])):
                pool.return_value.__enter__.return_value.map.side_effect = lambda lane, _: [lane(0)]
                inp = Path(tmp) / "one.json"
                bench11.save(inp, order)
                report = bench11.solve(inp, [cpu])
                self.assertEqual(report["candidates"], 1)
                result = bench11.read(Path(tmp) / "one/result.json")
                score = bench11.Checker(order, cache=False).check(result)
                self.assertTrue(score["valid"], score["errors"])
                self.assertEqual(score["products"], 3)
                results.append(result)
        self.assertEqual(*results)


if __name__ == "__main__":
    unittest.main()
