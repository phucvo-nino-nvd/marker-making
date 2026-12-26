"""Deterministic comparison fixtures. No solver, CUDA, or geometry checker invoked."""
import csv
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from phase4c.study import REFERENCE, summarize
from phase4e import compare as c


def save(path, value):
    path.write_text(json.dumps(value))


def synthetic_wave(root, seed):
    # Give every synthetic order a distinct snapshot and an already-audited
    # trace. The actual 4C study and combine code must accept this design.
    names = sorted(p.stem for p in Path("data/orders").glob("*.json"))
    arms = ["finish", "escape", "adapt"][::1 if seed != c.SEEDS[-1] else -1]
    cpus = list(range(22))
    hashes = {f"data/orders/{n}.json": "dummy" for n in names}
    hashes.update({n:"dummy" for n in ("phase4e/campaign.py", "solver/target/release/strip",
                   "pairs4c/cpu/libcutting.so", "pairs4c/cpu/libpopulation.so", "pairs4c/cpu/pair.json")})
    hashes["original/checker.py"] = REFERENCE
    meta = dict(seed=seed, orders=names, seconds=120, cores=cpus, arms=arms, sha256=hashes,
                settings={a:c.config(a) for a in arms}, topology={str(k):str(k) for k in cpus},
                kernel="test", python="test")
    root.mkdir()
    save(root/"manifest.json", meta)
    save(root/"counters.json", {a:{n:{} for n in names} for a in arms})
    audit = {}
    rows, jobs = [], []
    for wave, arm in enumerate(arms):
        fabric = {"finish":1000, "escape":998, "adapt":996}[arm]
        u = 87500/fabric
        for i, n in enumerate(names):
            folder = root/arm/str(seed)/"finish"/n
            folder.mkdir(parents=True)
            pair = cpus[2*i:2*i+2]
            blob = json.dumps([seed, n, arm]).encode()
            (folder/"120.json").write_bytes(blob)
            row = dict(arm=arm, order=n, verified=3, exit=119, u=u,
                       sha256=hashlib.sha256(blob).hexdigest())
            rows.append(row)
            jobs.append(dict(wave=wave, order=n, arm=arm, cores=",".join(map(str,pair)), exit_s=119))
            point = dict(s=20, n=3, u=u, area_mm2=875, fabric_mm2=fabric, length_mm=fabric)
            tr = dict(cpu=pair, seed=seed, order=n, budget_s=120, variant="finish", device="cpu",
                      stats=dict(duet_rounds=1), search4="finish", input_sha256="dummy",
                      timing=dict(main={"Native.search.14":dict(count=1, exclusive_s=.5)}),
                      events=[point], checkpoints={"120":point})
            save(folder/"trace.json", tr)
        audit[arm] = dict(u=u, length_m=11*fabric/1000, delta_pp=u-87.5,
                          saved_m=11*(1000-fabric)/1000, verified=33, on_time=11,
                          latest_exit=119, duet_orders=11, duet_failure=0,
                          search14_calls=11, search14_s=5.5,
                          at_s={str(t):u if t >= 20 else None for t in c.TIMES},
                          hit_s={"85":20,"86":20,"87":20})
    save(root/"audit.json", audit)
    with (root/"cases.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (root/"times.jsonl").write_text("".join(json.dumps(j)+"\n" for j in jobs))
    rebuilt, _ = summarize(root, True, hybrid=True)
    save(root/"study.json", dict(sha256=hashes, runs={root.name:rebuilt}))


class ComparisonTests(TestCase):
    def test_t87_misses_include_cap(self):
        result = c.t87([80, None, 100, 120])
        self.assertEqual(result["miss_rate"], .25)
        self.assertEqual(result["restricted_mean_s"], 105)
        self.assertEqual(c.t87([None]*6)["restricted_mean_s"], 120)
        with self.assertRaises(ValueError):
            c.t87([121])

    def test_sensitivity_repools_area_and_fabric(self):
        def event(area, fabric):
            return dict(area_mm2=area, fabric_mm2=fabric)
        cases = {1:{"finish":{c.OMIT:event(90,100), "small":event(9,10)},
                    "x":{c.OMIT:event(90,99), "small":event(9,10.5)}}}
        row = dict(length_m=1, hit_s={"87":None}, at_s={str(t):None for t in c.TIMES})
        data = c.diagnostics({1:{"finish":row,"x":row}}, cases, "x", "finish")
        self.assertAlmostEqual(data["delta_pp"], 9900/109.5-90)
        self.assertLess(data["without_V3207_BLUE"]["delta_pp"], 0)
        self.assertEqual(data["order_seed_pairs"], dict(n=2, wins=1, ties=0, losses=1))
        self.assertIsNone(data["curve"]["10"]["delta_pp"])

    def test_reject_incomplete_holdouts(self):
        with self.assertRaises(ValueError):
            c.check_design([dict(seed=s) for s in c.SEEDS[:-1]])
        with self.assertRaises(ValueError):
            c.check_design([dict(seed=c.SEEDS[0])]*6)

    def test_all_six_and_rejections(self):
        live_fingerprint = c.fingerprint
        def fixture_file(path):
            if path.is_absolute():
                return live_fingerprint(path)
            return REFERENCE if str(path) == "original/checker.py" else "dummy"
        with TemporaryDirectory() as tmp, patch.object(c, "fingerprint", fixture_file):
            roots = [Path(tmp)/str(s) for s in c.SEEDS]
            for path, seed in zip(roots, c.SEEDS):
                synthetic_wave(path, seed)
            row = c.compare(roots)["summary"]["adapt"]
            self.assertEqual(row["vs_escape"]["wins"], 6)
            self.assertEqual(row["vs_finish"]["order_seed_pairs"]["wins"], 66)
            self.assertEqual(row["vs_finish"]["order_means"]["wins"], 11)
            self.assertIsNone(row["vs_escape"]["curve"]["10"]["delta_pp"])
            self.assertAlmostEqual(row["vs_finish"]["delta_pp"], 87500/996-87.5)
            root = roots[0]
            for filename, mutate in (
                ("audit.json", lambda m: m["escape"].update(on_time=10)),
                ("audit.json", lambda m: m["finish"].update(verified=32)),
                ("manifest.json", lambda m: m["settings"]["adapt"].update(rust=False)),
                ("manifest.json", lambda m: m["sha256"].update({"extra.py":"changed"})),
            ):
                path = root/filename
                pristine = path.read_bytes()
                value = json.loads(pristine)
                mutate(value)
                save(path, value)
                with self.assertRaises(ValueError):
                    c.compare(roots)
                path.write_bytes(pristine)
            snapshot = next(root.glob("adapt/*/finish/*/120.json"))
            snapshot.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                c.compare(roots)
