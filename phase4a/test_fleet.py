"""Synthetic summary bundles, no native execution or remote access."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from phase3a.summarize import load, pool
from phase3b.review import REFERENCE
from phase4a.fleet import fleet


def dump(path, data):
    path.write_text(json.dumps(data))


def bundle(root, seed, gain):
    root.mkdir()
    names = [f"item{i}" for i in range(11)]
    tags = ["overlap", "duo", "compact"]
    files = ["solver/cutting/checker.py", "solver/cutting/solver.py",
             "solver/cutting/native/libcutting.so", "solver/cutting/native/libpopulation.so",
             "solver/target/release/strip", "phase4a/campaign.py", "phase3b/case.py",
             *[f"data/orders/{n}.json" for n in names]]
    meta = dict(orders=names, seeds=[seed], variants=tags, seconds=180, cores=list(range(24)),
                topology={i:str(i) for i in range(24)}, kernel=f"kernel-{seed}", python="3.12",
                sha256={name:"a"*64 for name in files})
    cases, times, arms, modes = [], [], {}, {}
    for j, tag in enumerate(tags):
        rows = []
        for i, n in enumerate(names):
            # An unchanged, heavier order makes pooled U differ from the mean of the rows.
            width = 2000 if i == 0 else 1000
            length = 1. - gain if tag == "duo" and i else 1.
            row = dict(seed=seed, arm=tag, order=n, width=width, area_mm2=850*width,
                       length_mm=1000*length, length_m=length, fabric_mm2=1000*length*width,
                       u=85/length, verified=3, ready=171, last=179, exit=179 if i else 181,
                       rss_mib=12, check_s=1, duet_s=2, layouts=5, improved=3)
            rows.append(row)
            c = 2*((i%4)*3+j)
            times.append(dict(order=n, seed=seed, variant=tag, wave=i//4, cores=f"{c},{c+1}",
                              first3=1, last=row["last"], exit_s=row["exit"], u=row["u"], gpu=0))
        cases.extend(rows)
        point = pool(rows)
        u = point["u"]
        omit = {n:pool([r for r in rows if r["order"] != n])["u"]-85 for n in names}
        point.update(delta_pp=u-85, saved_m=11-point["length_m"], hit_s=171 if u>=85 else None,
                     wins=sum(r["u"]>85 for r in rows), losses=sum(r["u"]<85 for r in rows),
                     delta90_m2=sum(r["fabric_mm2"]-r["area_mm2"]/.90 for r in rows)/1e6,
                     omit=omit)
        arms[tag] = dict(by_seed={seed:point})
        modes[tag] = dict(common_pp=u-85, hit85_s=point["hit_s"],
                          hit87_s=171 if u>=87 else None,
                          u_at={"30":80, "60":82+(u-85)/3, "120":83+(u-85)/2, "180":u})
        if seed != 727:
            modes[tag]["hit86_s"] = 170 if u>=86 else None
    dump(root/"manifest.json", meta)
    dump(root/"diagnostics.json", dict(curves={seed:dict(modes=modes)}))
    dump(root/"audit.json", dict(arms=arms, reference=REFERENCE, budget=180, seeds=[seed],
                                 orders=names, verified=3*len(cases)))
    with (root/"cases.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(cases[0]))
        w.writeheader()
        w.writerows(cases)
    (root/"times.jsonl").write_text("".join(json.dumps(t)+"\n" for t in times))


class FleetTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.roots = [Path(tmp.name)/str(seed) for seed in (727, 223, 317)]
        for root, gain in zip(self.roots, (-.01, .03, .02)):
            bundle(root, int(root.name), gain)

    def test_pooled_per_seed_deadlines_and_missing_hit(self):
        result = fleet(self.roots)
        self.assertTrue(result["kernel_differs"])
        self.assertEqual(result["seeds"], [223, 317, 727])
        self.assertEqual(set(result["comparisons"]), {"duo", "compact"})
        data = result["comparisons"]["duo"]
        combined = data["combined"]
        expected = sum(85*12/(12-10*d) for d in (.03,.02,-.01))/3
        self.assertAlmostEqual(combined["arms"]["duo"]["u"], expected)
        self.assertAlmostEqual(combined["delta_at_pp"]["120"], (expected-85)/2)
        self.assertEqual(combined["delta_at_pp"]["30"], 0.)
        self.assertAlmostEqual(combined["saved_m2"], .4/3)
        self.assertEqual((combined["wins"], combined["losses"], combined["ties"]), (20,10,3))
        self.assertEqual(combined["arms"]["duo"]["exited"], 30)
        self.assertEqual(combined["arms"]["duo"]["written"], 33)
        self.assertEqual(combined["arms"]["duo"]["valid"], 99)
        self.assertEqual(combined["arms"]["duo"]["hit86_s_count"], 2)
        self.assertIsNone(combined["arms"]["duo"]["hit86_s"])
        self.assertEqual(data["development"]["arms"]["duo"]["hit86_s"], 170)
        self.assertEqual(data["held_out"]["seeds"], [317, 727])
        self.assertLess(combined["paired"][727]["delta_pp"], 0.)
        self.assertEqual(len(combined["paired"][317]["omit_pp"]), 11)
        self.assertLess(combined["omit_min_pp"], combined["omit_max_pp"])
        json.dumps(result, allow_nan=False)

    def test_mismatched_hashes_including_binaries_fail_closed(self):
        path = self.roots[2]/"manifest.json"
        for name in ("solver/cutting/solver.py", "solver/cutting/native/libcutting.so",
                     "data/orders/item4.json"):
            original = load(path)
            changed = load(path)
            changed["sha256"][name] = "b"*64
            dump(path, changed)
            with self.subTest(name=name), self.assertRaises(ValueError):
                fleet(self.roots)
            dump(path, original)

    def test_reused_seed_or_checker_rejected(self):
        with self.assertRaises(ValueError):
            fleet([self.roots[0], self.roots[1], self.roots[0]])
        path = self.roots[1]/"audit.json"
        audit = load(path)
        audit["reference"] = "b"*64
        dump(path, audit)
        with self.assertRaises(ValueError):
            fleet(self.roots)

    def test_duplicate_lane_rejected(self):
        path = self.roots[2]/"times.jsonl"
        jobs = [json.loads(line) for line in path.read_text().splitlines()]
        jobs[11]["cores"] = jobs[0]["cores"]
        path.write_text("".join(json.dumps(job)+"\n" for job in jobs))
        with self.assertRaises(ValueError):
            fleet(self.roots)

    def test_wrong_core_count_rejected(self):
        path = self.roots[0]/"manifest.json"
        meta = load(path)
        meta["cores"] = meta["cores"][:22]
        dump(path, meta)
        with self.assertRaises(ValueError):
            fleet(self.roots)
