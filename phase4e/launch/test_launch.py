"""Structure and report checks for the replay, without touching a GPU."""
from copy import deepcopy
from unittest import TestCase

from .build import sources
from .replay import FIELDS, KEYS, validate_run


def fixture(arm):
    row = dict.fromkeys(KEYS, 10)
    row.update(rng_sha256="same", count_launches=1 if arm == "deferred" else 5,
               peak_words=64, peak_rows=8)
    if arm != "cpu":
        row["gpu"] = dict(dict.fromkeys(FIELDS, 1), attempts=6, success=5, errors=0)
    return dict(arm=arm, meta={"order":"example"},
                rows=[dict(deepcopy(row), phase=phase) for phase in ("cold", "repeat")])


class LaunchTests(TestCase):
    def test_private_transform(self):
        a, b = sources("immediate"), sources("deferred")
        self.assertNotIn("device.full(", a["placement.inc"])
        self.assertIn("device.full(n,m*turns)", b["placement.inc"])
        self.assertIn("s.pairs+=dev.flush", b["kernel.cpp"])
        self.assertIn("history[starts[i]+k]", b["backend.cu"])
        self.assertIn("b.history.gpu+b.used", b["backend.cu"])
        self.assertIn("starts[q]=base+q*n", b["backend.cu"])
        self.assertIn("b.rows=0; b.used=0;", b["backend.cu"])
        for files in (a, b):
            self.assertIn("watch4e::rng=s.rng", files["kernel.cpp"])
            self.assertEqual(files["backend.cu"].count("count_until<<<"), 1)

    def test_evidence(self):
        cpu, a, b = map(fixture, ("cpu", "immediate", "deferred"))
        validate_run(a, cpu, a)
        validate_run(b, cpu, a)
        for change in (dict(rng_sha256="different"), dict(peak_words=4*1024*1024+1),
                       dict(count_launches=0), dict(pairs=11)):
            bad = deepcopy(b)
            bad["rows"][1].update(change)
            with self.assertRaises(ValueError):
                validate_run(bad, cpu, a)
        bad = deepcopy(b)
        bad["rows"][0]["gpu"]["errors"] = 1
        with self.assertRaises(ValueError):
            validate_run(bad, cpu, a)
