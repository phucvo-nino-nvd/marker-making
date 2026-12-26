"""Check PGO provenance enforcement without building or running a DSO."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from phase4c import build
from phase4e import pgo


class TestPair(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = cpu = Path(tmp.name)/"cpu"
        self.dest = dest = cpu.parent/"pgo"
        cpu.mkdir()
        (dest/"counters").mkdir(parents=True)
        (cpu/pgo.CUT).write_bytes(b"cpu")
        (dest/pgo.CUT).write_bytes(b"pgo")
        for folder in (cpu, dest):
            (folder/pgo.POP).write_bytes(b"population")
        (dest/"counters"/"kernel.gcda").write_bytes(b"adcg"+bytes(16))
        commands = {k: ["g++", *build.compile_args("cpu", k), str(cpu/k)] for k in build.SOURCES}
        base = dict(mode="cpu", compiler="GCC test", commands=commands, source=build.headers(),
                    defines=build.MODES["cpu"], binaries={k: build.sha(cpu/k) for k in build.SOURCES})
        pgo.save(cpu/"pair.json", base)
        rows = {name: dict(input_sha256=build.sha(pgo.ROOT/"data/orders"/f"{name}.json"),
                           pose_sha256="1"*64, checkpoint_sha256="2"*64, n_items=1, checker_valid=True)
                for name in pgo.TRAIN}
        train = dict(recipe=pgo.RECIPE.copy(), orders=rows, driver_sha256=build.sha(Path(pgo.__file__)))
        pgo.save(dest/"training.json", train)
        generate, use = pgo.commands("g++", dest)
        self.meta = dict(base, mode="pgo", generate=generate, commands={pgo.CUT: use, pgo.POP: commands[pgo.POP]},
                         cpu_pair_sha256=build.sha(cpu/"pair.json"),
                         training=train, training_sha256=build.sha(dest/"training.json"),
                         binaries={k: build.sha(dest/k) for k in build.SOURCES}, counters=pgo.counter_hashes(dest))
        pgo.save(dest/"pair.json", self.meta)

    def modified(self):
        (self.dest/"pair.json").write_text(json.dumps(self.meta))
        with self.assertRaises(ValueError):
            pgo.validate(self.dest)

    def test_valid(self):
        self.assertEqual(pgo.validate(self.dest), self.meta)

    def test_unapproved_flags(self):
        self.meta["commands"][pgo.CUT].insert(1, "-ffast-math")
        self.modified()

    def test_counter_drift(self):
        (self.dest/"counters"/"kernel.gcda").write_bytes(b"adcg"+bytes(20))
        self.modified()

    def test_cpu_binary_as_trained(self):
        (self.dest/pgo.CUT).write_bytes((self.parent/pgo.CUT).read_bytes())
        self.meta["binaries"][pgo.CUT] = build.sha(self.dest/pgo.CUT)
        self.modified()

    def test_unmatched_population(self):
        (self.dest/pgo.POP).write_bytes(b"other population")
        self.meta["binaries"][pgo.POP] = build.sha(self.dest/pgo.POP)
        self.modified()

    def test_wrong_seed_even_with_fresh_hash(self):
        self.meta["training"]["recipe"]["seed"] = 223
        path = self.dest/"training.json"
        path.write_text(json.dumps(self.meta["training"]))
        self.meta["training_sha256"] = build.sha(path)
        self.modified()

    def test_parity_failure_suppresses_speedup(self):
        bad = dict(matched=False, feasible=True)
        self.assertEqual(pgo.summary([bad]), {"matched": 0, "total": 1})


if __name__ == "__main__":
    unittest.main()
