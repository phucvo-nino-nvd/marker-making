import os
import unittest
from unittest.mock import patch

from phase4e.campaign import config, devices


class Campaign(unittest.TestCase):
    def test_balanced_order(self):
        from phase4e.confirm import design
        for candidates in (["pgo"], ["escape+pgo","pgo"]):
            schedule = design(candidates)
            self.assertEqual(len({w["seed"] for w in schedule}), 6)
            self.assertEqual(len({tuple(w["arms"]) for w in schedule}), 6)
            for a in schedule[0]["arms"]:
                for pos in range(len(schedule[0]["arms"])):
                    self.assertIn(sum(w["arms"][pos] == a for w in schedule), (1, 2))
                for b in schedule[0]["arms"]:
                    if a != b:
                        self.assertEqual(sum(w["arms"].index(a) < w["arms"].index(b)
                                             for w in schedule), 3)
        with self.assertRaises(ValueError):
            design(["pgo+escape", "escape+pgo"])

    def test_controls(self):
        a, b = config("finish"), config("escape")
        self.assertEqual(a["lib"], "pairs4c/cpu")
        self.assertEqual(a["flags"]["IU_D_ESCAPE"], "0")
        a["flags"]["IU_D_ESCAPE"] = "1"
        self.assertEqual(a, b)
        for arm in ("both", "pop", "place"):
            gpu = config("escape+" + arm)
            self.assertTrue(gpu["gpu"])
            gpu["gpu"] = None
            self.assertEqual(gpu, config("escape+pack"))

    def test_incompatible(self):
        for tag in ("", "unknown", "pack+both", "avx+pgo", "pop+place", "large+gate", "arch0",
                    "adapt+adapt", "escape+gate", "arch1+arch3", "finish+escape", "../cpu"):
            with self.assertRaises(ValueError, msg=tag):
                config(tag)

    def test_no_unrequested_features(self):
        cfg = config("large+pgo+arch3+adapt")
        self.assertIsNone(cfg["gpu"])
        self.assertEqual(cfg["lib"], "pairs4c/pgo")
        self.assertEqual(cfg["flags"], dict(IU_D_ESCAPE="1", IU_D_LAYOUT="0", IU_D_REGION="0",
                                             IU_E_ESCAPE="large", IU_E_ARCHIVE="3", IU_E_ADAPT="1"))
        self.assertFalse(any(k.startswith("IU_E") for k in config("escape")["flags"]))

    def test_explicit_devices_only(self):
        one = "GPU-11111111-2222-3333-4444-555555555555"
        two = one[:-1]+"6"
        for value in ("", "0,1", one, one+","+one, "GPU-a,GPU-b"):
            with patch.dict(os.environ, PHASE4E_DEVICES=value), self.assertRaises(ValueError):
                devices()
        with patch.dict(os.environ, PHASE4E_DEVICES=one+","+two):
            self.assertEqual(devices(), [one, two])
