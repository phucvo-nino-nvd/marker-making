"""CPU-only tests for the opt-in CUDA controls. Run python -m unittest phase3a.gpu_test."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from solver.cutting import population
from solver.cutting.model import Order
from solver.cutting.native import Native


class BatchTests(unittest.TestCase):
    def test_budget(self):
        choose = population._adaptive_batch
        self.assertEqual(choose(0., .25, 0), 64)
        self.assertEqual([choose(.00004, left, 1) for left in (.25, .03, .002, .001)],
                         [512, 128, 32, 0])
        self.assertEqual(choose(.00004, .001, 0), 32)
        self.assertEqual(choose(.000001, float("inf"), 1), 1024)

    @patch.object(population, "population_available", return_value=False)
    def test_modes_and_constructor_precedence(self, _):
        with patch.dict(os.environ):
            os.environ.pop("IU_CUDA_BATCH", None)
            os.environ.pop("IU_CUDA_TRACE", None)
            default = population.Population(None)
            self.assertEqual(default._batch_size(None, .2, 1), 512)
            self.assertFalse(default._measure_cuda)
            for n in population._CUDA_BATCHES:
                os.environ["IU_CUDA_BATCH"] = str(n)
                self.assertEqual(population.Population(None)._batch_size(None, .2, 1), n)
            os.environ["IU_CUDA_BATCH"] = "0"
            self.assertEqual(population.Population(None)._batch_size(None, .2, 1), 512)
            os.environ["IU_CUDA_BATCH"] = "adaptive"
            self.assertEqual(population.Population(None, batch=11)._batch_size(None, .2, 1), 11)

    @unittest.skipUnless(population.population_available(), "build the CPU kernels first")
    def test_denied_cuda_keeps_cpu_proposals(self):
        order = Order(json.loads(Path("data/orders/228.json").read_text()), "free", {})
        items = order.items((1, 0, 0, 0))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ):
            trace = Path(tmp) / "fallback.jsonl"
            # Mismatched visibility must never attempt a CUDA lease.
            os.environ.update(IU_CUDA="1", IU_CUDA_UUID="GPU-00000000-0000-0000-0000-000000000000",
                              IU_CUDA_GATES=tmp, CUDA_VISIBLE_DEVICES="")
            os.environ.pop("IU_CUDA_BATCH", None)
            os.environ.pop("IU_CUDA_TRACE", None)
            baseline = population.Population(Native(order), rows=192, cuda=False)
            try:
                expected = baseline.search(items, 223, generations=3)
                self.assertIsNotNone(expected)
            finally:
                baseline.close()
            modes = [*population._CUDA_BATCHES, "adaptive"]
            for mode in modes:
                os.environ.update(IU_CUDA_BATCH=str(mode), IU_CUDA_TRACE=str(trace))
                pop = population.Population(Native(order), rows=192, cuda=True)
                try:
                    self.assertEqual(pop.search(items, 223, generations=3), expected)
                    self.assertEqual(pop.stats["cpu_layouts"], baseline.stats["cpu_layouts"])
                    self.assertEqual(pop.stats["cuda_layouts"], 0)
                    self.assertEqual(pop.stats["acquired"], 0)
                finally:
                    pop.close()
            logs = [json.loads(line) for line in trace.read_text().splitlines()]
            self.assertEqual([e["reason"] for e in logs if e["event"] == "fallback"],
                             ["unconfigured"] * len(modes))


if __name__ == "__main__":
    unittest.main()
