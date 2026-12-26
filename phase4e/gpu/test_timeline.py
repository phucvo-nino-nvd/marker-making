import unittest
from phase4e.gpu.timeline import summary


class IntervalTests(unittest.TestCase):
    def test_overlap(self):
        s = summary([(0, 20), (5, 17), (12, 25), (29, 32)])
        self.assertEqual(s["calls"], 4)
        self.assertAlmostEqual(s["union_s"]*1e9, 28)
        self.assertAlmostEqual(s["cumulative_s"]*1e9, 48)

    def test_invalid(self):
        for bad in ([], [(20, 1)], [(-1, 1)]):
            with self.assertRaises(ValueError):
                summary(bad)
