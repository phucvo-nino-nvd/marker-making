"""Exercise EPGo provenance checks without loading any of the test files."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from phase4c import build
from phase4e import pgo
from . import pair


class PairTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        cpu, dest = root / "cpu", root / "epgo"
        self.dest = dest
        cpu.mkdir()
        (dest / "counters").mkdir(parents=True)
        (dest / "source/population").mkdir(parents=True)
        (dest / "counters/count.gcda").write_bytes(b"adcg" + bytes(15))
        for name in pair.LIBS:
            (cpu / name).write_bytes(("cpu " + name).encode())
            (dest / name).write_bytes(("epgo " + name).encode())
            (dest / (name + ".class")).write_text("".join(
                f"Class iu::{cls}\n   size=16 align=8\n" for cls in pair.SHARED))
        exported = patch.object(pair, "exports", return_value=["fixture"])
        exported.start()
        self.addCleanup(exported.stop)
        args = {k: ["g++", *build.compile_args("cpu", k), str(cpu / k)] for k in pair.LIBS}
        control = dict(mode="cpu", compiler="GCC test", source=build.headers(), commands=args,
                       defines=build.MODES["cpu"], binaries={k: build.sha(cpu / k) for k in pair.LIBS})
        pgo.save(cpu / "pair.json", control)
        for name, data in pair.sources(control).items():
            (dest / "source" / name).write_bytes(data)
        rows = {n: dict(input_sha256=build.sha(pgo.ROOT / "data/orders" / (n + ".json")),
                        pose_sha256="1"*64, checkpoint_sha256="2"*64, n_items=1, checker_valid=True)
                for n in pgo.TRAIN}
        training = dict(recipe=pgo.RECIPE, orders=rows, driver_sha256=build.sha(Path(pgo.__file__)))
        pgo.save(dest / "training.json", training)
        generate, release = pair.commands("g++", dest)
        self.meta = dict(control, mode="epgo", defines=control["defines"] + pair.FLAGS,
                         drivers=pair.drivers(), training=training, training_binary_sha256="5"*64,
                         cpu_pair_sha256=build.sha(cpu / "pair.json"), abi=pair.abi(dest),
                         training_sha256=build.sha(dest / "training.json"),
                         private_source=pair.tree(dest / "source", control),
                         binaries={k: build.sha(dest / k) for k in pair.LIBS},
                         commands=release, generate=generate, counters=pgo.counter_hashes(dest))
        pgo.save(dest / "pair.json", self.meta)

    def test_valid(self):
        self.assertEqual(pair.validate(self.dest), self.meta)
        changed = {k for k, v in self.meta["source"].items() if v != self.meta["private_source"][k]}
        self.assertEqual(changed, {"profile.hpp", "relax.hpp"})

    def test_changed_header_even_with_fresh_hash(self):
        path = self.dest / "source/profile.hpp"
        path.write_bytes(path.read_bytes() + b"// changed\n")
        self.meta["private_source"]["profile.hpp"] = build.sha(path)
        (self.dest / "pair.json").write_text(json.dumps(self.meta))
        with self.assertRaisesRegex(ValueError, "Private headers"):
            pair.validate(self.dest)

    def test_reused_cpu_population_even_with_fresh_hash(self):
        lib = self.dest / pgo.POP
        lib.write_bytes((self.dest.parent / "cpu" / pgo.POP).read_bytes())
        self.meta["binaries"][pgo.POP] = build.sha(lib)
        (self.dest / "pair.json").write_text(json.dumps(self.meta))
        with self.assertRaisesRegex(ValueError, "Wrong library pair"):
            pair.validate(self.dest)

    def test_changed_alignment(self):
        dump = self.dest / (pgo.POP + ".class")
        dump.write_text(dump.read_text().replace("align=8", "align=16"))
        with self.assertRaisesRegex(ValueError, "Mixed table"):
            pair.validate(self.dest)

    def test_unexpected_population_flag(self):
        self.meta["commands"][pgo.POP].insert(1, "-ffast-math")
        (self.dest / "pair.json").write_text(json.dumps(self.meta))
        with self.assertRaisesRegex(ValueError, "commands"):
            pair.validate(self.dest)

    def test_suppress_ratios_on_divergence(self):
        row = dict(matched=False, feasible=True)
        self.assertEqual(pair.summary([row], {}), dict(matched=0, total=1))
