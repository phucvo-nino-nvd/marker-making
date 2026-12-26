"""Browser-level smoke tests, private localhost only, no external page assets.

Run with PYTHONPATH=. python test/test_finals_browser.py after installing
Playwright Chromium. WEB_EVIDENCE=1 also writes snapshots and downloads to
autoresearch/runs/web/ in a distinct directory for each run.
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import unittest
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None

from final_checker import check
from frontend import server
from frontend.finals_api import FinalService


ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "autoresearch" / "runs"
DON = {
    "W": 175,
    "order": {"S": 31, "L": 17},
    "pieces": [
        {"size": size, "id": "C&<1>", "quantity": n,
         "vertices": [[-2, 3], [w, 3], [w, h], [-2, h]]}
        for size, w, h, n in [("S", 50, 38, 2), ("L", 61, 40, 1)]
    ],
}
LIMITS = {"max_layers": 5, "max_sets": 3, "max_length_mm": 175}


@unittest.skipUnless(sync_playwright, "Install Playwright for the optional browser tests")
class FinalsBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = None
        if os.environ.get("WEB_EVIDENCE"):
            (RUNS / "web").mkdir(exist_ok=True, parents=True)
            cls.out = Path(tempfile.mkdtemp(prefix="e2e-", dir=RUNS / "web"))
            print("Browser evidence", cls.out, flush=True)
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        env = dict(OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", OMP_NUM_THREADS="1", CUDA_VISIBLE_DEVICES="")
        if (RUNS / "browser").is_dir() and not os.getenv("PLAYWRIGHT_BROWSERS_PATH"):
            env["PLAYWRIGHT_BROWSERS_PATH"] = str(RUNS / "browser")
        override = patch.dict(os.environ, env)
        override.start()
        cls.addClassCleanup(override.stop)
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = cls.playwright.chromium.launch(args=["--disable-gpu"])
        cls.addClassCleanup(cls.browser.close)
        cls.service = FinalService(Path(cls.tmp.name))
        cls.service.parallel = 1
        cls.service.gpu = False
        # A fresh checkout can exercise sample loading without organizer data.
        fixture = Path(__file__).with_name("fixtures") / "one-size.json"
        samples = patch.dict("frontend.finals_api.SAMPLES", {fixture.name: fixture})
        samples.start()
        cls.addClassCleanup(samples.stop)
        overrides = patch.multiple(server, PASSWORD="", finals=cls.service)
        overrides.start()
        cls.addClassCleanup(overrides.stop)
        cls.addClassCleanup(cls.service.close)
        cls.http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.url = f"http://127.0.0.1:{cls.http.server_port}"
        cls.end = threading.Event()

        def tick():
            while not cls.end.wait(.02):
                cls.service.tick()

        cls.worker = threading.Thread(target=tick, daemon=True)
        cls.worker.start()
        cls.loop = threading.Thread(target=cls.http.serve_forever, daemon=True)
        cls.loop.start()

    @classmethod
    def tearDownClass(cls):
        cls.end.set()
        cls.worker.join()
        cls.http.shutdown()
        cls.loop.join()
        cls.http.server_close()

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 1366, "height": 768})
        self.page.set_default_timeout(15_000)
        self.p = self.page.locator
        self.errors = []
        self.requests = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))

        def record(request):
            if not request.url.startswith(self.url + "/"):
                self.errors.append("Non-local request " + request.url)
            if request.url.endswith("/api/plan"):
                self.requests.append(request.post_data_json)

        self.page.on("request", record)
        self.page.goto(self.url)
        self.p("#run:enabled").wait_for()
        self.p("#seconds").fill("1")

    def tearDown(self):
        self.page.close()
        self.assertEqual(self.errors, [])

    def shot(self, name):
        if self.out:
            self.page.screenshot(path=self.out / (name + ".png"), full_page=True)

    def download(self, button, binary=False):
        with self.page.expect_download() as d:
            self.p("#" + button).click()
        file = d.value
        if self.out:
            file.save_as(self.out / file.suggested_filename)
        return file.path().read_bytes() if binary else file.path().read_text()

    def file(self, name="bo-rap.json", inp=DON):
        self.p("#pick").set_input_files(dict(name=name, mimeType="application/json",
                                           buffer=json.dumps(inp).encode()))
        expect(self.p("#filename")).to_have_text(name.removesuffix(".json"))

    def solve(self):
        self.p("#run").click()
        self.p("#stop").wait_for(state="hidden")
        self.assertTrue(self.p("#jobError").is_hidden(), self.p("#jobError").inner_text())
        expect(self.p("#result")).to_be_visible()

    def width_ok(self, width):
        self.page.set_viewport_size({"width": width, "height": 800})
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), width)

    def test_marker_edit_and_export(self):
        self.shot("start")
        self.file(inp=dict(DON, extra="not a solver field"))
        self.p("input[value=marker]").check()
        self.p("#manualMix").check()
        self.p("#mixS").fill("2")
        expect(self.p("#mixM")).to_be_disabled()
        self.solve()
        self.assertNotIn("extra", self.requests[-1]["input"])
        mix = {"S": 2, "L": 1}
        result = json.loads(self.download("download"))
        score = check(DON, result, mix=mix)
        self.assertTrue(score["valid"], score)
        self.assertEqual(len(result["placements"]), 5)
        expect(self.p("#view polygon")).to_have_count(5)
        self.p("#showSet").select_option("1")
        expect(self.p("#view .part:not(.dim)")).to_have_count(2)
        self.p("#showSet").select_option("")
        self.shot("marker")
        self.p("#zoomButtons [data-zoom='1.5']").click()
        expect(self.p("#zoomButtons .fit")).to_have_text("150%")
        self.p("#zoomButtons .fit").click()
        expect(self.p("#zoomButtons .fit")).to_have_text("100%")
        self.p("#edit").click()
        self.p("#part").select_option("1")
        self.p("#detach").click()
        expect(self.p("#editError")).to_contain_text("Thiếu 1 chi tiết")
        expect(self.p("#saveEdit")).to_be_disabled()
        expect(self.p("#repack")).to_be_disabled()
        self.shot("missing")
        self.p("#detach").click()
        expect(self.p("#saveEdit")).to_be_enabled()
        # An edited point outside the fabric cannot reach the download.
        self.p("#posY").fill("999")
        self.p("#posY").press("Tab")
        expect(self.p("#editError")).to_be_visible()
        expect(self.p("#saveEdit")).to_be_disabled()
        self.p("#undo").click()
        expect(self.p("#saveEdit")).to_be_enabled()

        # A drag and a keyboard move use the sheet's lower-left coordinate system.
        box = self.p("#editView [data-part='1'] polygon").bounding_box()
        left = float(self.p("#posX").input_value())
        self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        self.page.mouse.down()
        self.page.mouse.move(box["x"] + box["width"] / 2 + 12, box["y"] + box["height"] / 2)
        self.page.mouse.up()
        moved = float(self.p("#posX").input_value())
        self.assertGreater(moved, left)
        self.p("#editView").press("ArrowRight")
        self.assertAlmostEqual(float(self.p("#posX").input_value()), moved + 1)
        # Lock copy #2 in a deliberately inconvenient spot and repair the rest.
        self.p("#posX").fill("9")
        self.p("#posX").press("Tab")
        self.p("#posY").fill("5")
        self.p("#posY").press("Tab")
        self.p("#angle").select_option("180")
        self.p("#pin").check()
        expect(self.p("#posY")).to_be_disabled()
        self.p("#repack").click()
        expect(self.p("#repack")).to_be_visible(timeout=15_000)
        expect(self.p("#saveEdit")).to_be_enabled()
        self.shot("editor")
        rule = dict(marker_id=1, set_id=1, size="S", piece_id="C&<1>", copy=1, angle=180, x=9, y=5)
        self.assertEqual(self.requests[-1]["constraints"], [rule])
        self.p("#saveEdit").click()
        edited = json.loads(self.download("download"))
        score = check(DON, edited, mix=mix, constraints=[rule])
        self.assertTrue(score["valid"], score)
        self.assertEqual(score["angles"][1], 180)
        self.p("[data-choice='0']").click()
        self.assertEqual(json.loads(self.download("download")), result)

    def test_order_options_report_and_limits(self):
        self.file("ordre-<x>.json")
        for key, value in LIMITS.items():
            self.p("#" + key).fill(str(value))
        self.p("#rotation").select_option("set")
        self.solve()
        expect(self.p("#choices button")).to_have_count(3)
        expect(self.p("#edit")).to_be_enabled()
        self.assertEqual(self.requests[-1]["limits"], LIMITS)
        self.shot("order")
        plans, scores = [], []
        for i in range(3):
            self.p(f"[data-choice='{i}']").click()
            plan = json.loads(self.download("download"))
            self.assertNotIn(plan, plans)
            plans.append(plan)
            score = check(DON, plan, rotation="set", limits=LIMITS)
            self.assertTrue(score["valid"], score)
            scores.append(score["utilization_pct"])
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.p("[data-choice='0']").click()
        self.p("#edit").click()
        expect(self.p("#angle")).to_be_disabled()
        self.p("#closeEditor").click()
        self.p("#marker").select_option(index=1)
        svg = ElementTree.fromstring(self.download("drawing"))
        self.assertEqual(svg.attrib["height"], "175mm")
        self.assertGreater(len(svg.findall(".//{*}polygon")), 0)
        html = self.download("report")
        self.assertIn("Định mức từng cỡ", html)
        self.assertNotIn("<x>", html)
        self.assertEqual(html.count("<figure>"), len(plans[0]["markers"]))
        self.assertEqual(html.count("<polygon "), len(plans[0]["placements"]))
        self.assertIn("phút", html)
        self.assertIn(self.p("#areaDetail").inner_text(), html)
        report = self.browser.new_page()
        try:
            report.on("request", lambda req: self.errors.append("Report request " + req.url))
            report.set_content(html)
            self.assertEqual(report.locator("h1").text_content(), "ordre-<x>")
            self.assertEqual(report.locator("script").count(), 0)
            pdf = report.pdf(prefer_css_page_size=True)
            self.assertTrue(pdf.startswith(b"%PDF-"))
            if self.out:
                (self.out / "printed.pdf").write_bytes(pdf)
        finally:
            report.close()
        self.p("#theme").click()
        self.shot("dark")
        for width in [1050, 820, 600, 390, 320]:
            self.width_ok(width)
            if width == 390:
                self.shot("mobile")
        self.p("#clearLimits").click()
        self.p("#max_length_mm").fill("1")
        self.p("#run").click()
        expect(self.p("#jobError")).to_be_visible(timeout=15_000)
        expect(self.p("#warnings")).to_contain_text("lần tính trước")
        self.assertEqual(json.loads(self.download("download")), plans[0])

    def test_long_marker_and_settings_change(self):
        self.file("long.json", dict(DON, W=40))
        self.p("input[value=marker]").check()
        self.p("#manualMix").check()
        self.p("#mixS").fill("11")
        self.p("#mixL").fill("0")
        self.p("#seconds").fill("2")
        self.p("#run").click()
        self.p("#view polygon").first.wait_for()
        self.p("#zoomButtons [data-zoom='1.5']").click()
        self.p("#showSet").select_option("11")
        self.p("#stop").wait_for(state="hidden")
        expect(self.p("#zoomButtons .fit")).to_have_text("150%")
        expect(self.p("#showSet")).to_have_value("11")
        expect(self.p("#view .part:not(.dim)")).to_have_count(2)
        svg = self.p("#view svg")
        box = svg.bounding_box()
        before = svg.get_attribute("viewBox")
        self.page.mouse.move(box["x"] + box["width"]/2, box["y"] + box["height"]/2)
        self.page.mouse.down()
        self.page.mouse.move(box["x"] + box["width"]/4, box["y"] + box["height"]/2, steps=8)
        self.page.mouse.up()
        self.assertNotEqual(svg.get_attribute("viewBox"), before)
        expect(self.p("#editor")).to_be_hidden()
        self.shot("long-marker")
        self.p("#rotation").select_option("fixed")
        expect(self.p("#pending")).to_be_visible()
        self.p("#rotation").select_option("free")
        expect(self.p("#pending")).to_be_hidden()
        self.p("#mixS").fill("5")
        expect(self.p("#pending")).to_be_visible()
        self.p("#mixS").fill("11")
        expect(self.p("#pending")).to_be_hidden()
        result = json.loads(self.download("download"))
        self.assertTrue(check(dict(DON, W=40), result, mix={"S": 11})["valid"])

    def test_edit_two_markers_without_losing_locks(self):
        # Numeric IDs are legal, including the same numeric ID in multiple sizes.
        order = dict(DON, pieces=[dict(p, id=4) for p in DON["pieces"]])
        self.file("numeric.json", order)
        for key, value in LIMITS.items():
            self.p("#" + key).fill(str(value))
        self.solve()
        first = json.loads(self.download("download"))
        self.assertGreater(len(first["markers"]), 1)
        self.p("#edit").click()
        self.p("#pin").check()
        expect(self.p("#saveEdit")).to_be_enabled()
        self.p("#saveEdit").click()
        self.p("#marker").select_option(index=1)
        self.p("#edit").click()
        self.p("#pin").check()
        self.p("#repack").click()
        expect(self.p("#repack")).to_be_visible(timeout=15_000)
        expect(self.p("#saveEdit")).to_be_enabled()
        req = self.requests[-1]
        ids = [row["marker_id"] for row in first["markers"]]
        self.assertEqual(req["target_marker"], ids[1])
        self.assertEqual([r["marker_id"] for r in req["constraints"]], ids[:2])
        self.assertEqual([r["piece_id"] for r in req["constraints"]], [4, 4])
        self.p("#saveEdit").click()
        after = json.loads(self.download("download"))
        self.assertEqual(after["markers"], first["markers"])

        def unchanged_markers(plan):
            return [pl for pl in plan["placements"] if pl["marker_id"] != ids[1]]

        self.assertEqual(unchanged_markers(first), unchanged_markers(after))
        score = check(order, after, limits=LIMITS, constraints=req["constraints"])
        self.assertTrue(score["valid"], score)
        for index in [0, 1]:
            self.p("#marker").select_option(index=index)
            self.p("#edit").click()
            expect(self.p("#lockCount")).to_contain_text("1 vị trí khóa")
            self.p("#closeEditor").click()
        self.shot("locked-markers")
        self.p("[data-choice='0']").click()
        self.assertEqual(json.loads(self.download("download")), first)

    def test_auto_single_size_and_files(self):
        self.p("#samples").select_option("one-size.json")
        expect(self.p("#filename")).to_have_text("one-size")
        self.p("#rotation").select_option("fixed")
        self.p("input[value=marker]").check()
        self.p("#max_sets").fill("4")
        self.solve()
        self.assertNotIn("mix", self.requests[-1])
        self.assertEqual(self.requests[-1]["limits"], {"max_sets": 4})
        result = json.loads(self.download("download"))
        n = len({p["set_id"] for p in result["placements"]})
        score = check(self.requests[-1]["input"], result, rotation="fixed", mix={"M": n}, limits={"max_sets": 4})
        self.assertTrue(score["valid"], score)
        self.assertLessEqual(n, 4)
        self.assertEqual(set(score["angles"]), {0})
        self.p("#edit").click()
        expect(self.p("#angle")).to_be_disabled()
        self.p("#closeEditor").click()
        self.shot("auto")
        expect(self.p("#run")).to_be_in_viewport()
        expect(self.p("#max_layers")).to_have_attribute("placeholder", "1")

    def test_batch_and_early_stop(self):
        self.file("first.json")
        self.file("second.json", dict(DON, W=275, order={"S": 63, "L": 21}))
        self.p("#selectAll").check()
        self.solve()
        expect(self.p("#batch")).to_contain_text("2 hợp lệ")
        self.assertEqual(len(self.requests), 2)
        values = self.page.evaluate("""[...files.values()].map(f=> {
          const s=f.plan.candidates[f.plan.best].score; return [s.area_mm2,s.fabric_mm2,s.utilization_pct]
        })""")
        expected = 100 * sum(row[0] for row in values) / sum(row[1] for row in values)
        self.assertIn(f"{expected:.2f}%".replace(".", ","), self.p("#batch").inner_text())
        archive = self.download("archive", binary=True)
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            self.assertEqual(len(z.namelist()), 2)
            self.assertIsNone(z.testzip())
            for name, request in zip(z.namelist(), self.requests):
                self.assertTrue(check(request["input"], json.loads(z.read(name)))["valid"])
        self.shot("batch")
        self.p(".select-file").first.click()
        self.p("#seconds").fill("20")
        self.p("#run").click()
        self.p("#stop").click()
        expect(self.p("#stop")).to_be_hidden()
        self.assertIn("Đã dừng", self.p("#state").inner_text())
        self.assertTrue(check(DON, json.loads(self.download("download")))["valid"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
