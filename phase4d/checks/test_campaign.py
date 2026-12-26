"""Verify 4D flag isolation at the boundary where the worker would be launched."""
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from phase4d import campaign as d


class CampaignTest(TestCase):
    def test_selection(self):
        for tag in ("cpu", "rust", "escape+escape", "layout+unknown", "", "finish+region"):
            with self.assertRaises(ValueError):
                d.config(tag)
        self.assertEqual(d.config("region+escape")["flags"],
                         {"IU_D_REGION":"1", "IU_D_ESCAPE":"1", "IU_D_LAYOUT":"0"})

    def test_frame(self):
        args = SimpleNamespace(output=Path("runs"), seconds=45, seed=223,
                               cores=[0,1,2,3], orders=["228", "9968"])

        def capture(job):
            _, _, _, name, model, cpus = job
            self.assertEqual(model, "finish")
            return dict(name=name, cpus=cpus, env=d.c.trial.child_env(model, Path(name), None))

        with (patch.dict(os.environ, IU_D_ESCAPE="1", IU_D_REGION="1", IU_D_LAYOUT="1",
                         IU_D_OTHER="1", IU_C_RUST="0", IU_CUDA="1"),
              patch.object(d.c, "config", d.config), patch.object(d.c.trial, "launch", capture)):
            for wave, tag in enumerate(["finish", "region", "escape", "layout", "finish"]):
                rows = d.launch(args, wave, tag)
                self.assertEqual([r["cpus"] for r in rows], [[0,1],[2,3]])
                for r in rows:
                    env = r["env"]
                    self.assertEqual(r["arm"], tag)
                    self.assertEqual({k:v for k,v in env.items() if k.startswith("IU_D_")},
                                     d.config(tag)["flags"])
                    self.assertEqual(env["IU_C_RUST"], "1")
                    self.assertEqual(env["CUTTING_LIB_DIR"], str(Path("pairs4c/cpu").resolve()))
                    self.assertNotIn("IU_CUDA", env)
