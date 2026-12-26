"""Regression test for mixed profile layouts. Never load the deliberately mismatched files."""
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory
from unittest import TestCase

from phase4c.build import validate


class PairTest(TestCase):
    def test_crossed_population_is_rejected_before_loading(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)/"next"
            copytree("pairs4c/next", d)
            validate(d)
            copyfile("pairs4c/stock/libpopulation.so", d/"libpopulation.so")
            with self.assertRaisesRegex(ValueError, "libpopulation"):
                validate(d)

    def test_stale_source_and_flags(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp)/"cpu"
            copytree("pairs4c/cpu", d)
            manifest = d/"pair.json"
            meta = json.loads(manifest.read_bytes())
            saved = meta["source"]
            meta["source"] = {}
            manifest.write_text(json.dumps(meta))
            with self.assertRaisesRegex(ValueError, "Stale"):
                validate(d)
            meta["source"] = saved
            meta["commands"]["libcutting.so"].insert(1,"-DIU_C_PACK")
            manifest.write_text(json.dumps(meta))
            with self.assertRaisesRegex(ValueError, "flags"):
                validate(d)
