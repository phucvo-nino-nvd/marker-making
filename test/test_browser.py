"""Browser-level smoke tests, private localhost only, no external page assets.

Run with PYTHONPATH=. python test/test_browser.py after installing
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

from solver.cutting.checker import check
from frontend import server
from frontend.api import CuttingService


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
class CuttingBrowser(unittest.TestCase):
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
        cls.service = CuttingService(Path(cls.tmp.name))
        cls.service.parallel = 1
        cls.service.gpu = False
        overrides = patch.multiple(server, PASSWORD="", cutting=cls.service, WORK=Path(cls.tmp.name),
                                   jobs={}, settings={"parallel": 1})
        overrides.start()
        cls.addClassCleanup(overrides.stop)
        cls.addClassCleanup(cls.service.close)
        cls.http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.url = f"http://127.0.0.1:{cls.http.server_port}"
        cls.end = threading.Event()

        cls.worker = threading.Thread(target=server.schedule, args=(cls.end,), daemon=True)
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
        self.p("#seconds[max]").wait_for()
        expect(self.p("#welcome")).to_be_visible()
        expect(self.p("#fileList")).to_be_empty()
        expect(self.p("#run")).to_be_disabled()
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
        self.page.keyboard.press("Escape")
        self.p("#run").click()
        self.p("#stop").wait_for(state="hidden")
        self.assertTrue(self.p("#jobError").is_hidden(), self.p("#jobError").inner_text())
        expect(self.p("#result")).to_be_visible()

    def width_ok(self, width):
        self.page.set_viewport_size({"width": width, "height": 800})
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), width)

    def test_open_index_without_server(self):
        page = self.browser.new_page()
        self.addCleanup(page.close)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda r: errors.append(r.url) if not r.url.startswith("file:") else None)
        page.goto((ROOT / "frontend/index.html").as_uri())
        expect(page.locator("html")).to_have_attribute("lang", "vi")
        expect(page.locator(".menus button")).to_have_text(["Tệp", "Cấu hình", "Trợ giúp"])
        expect(page.locator("#files .notice")).to_have_count(0)
        expect(page.locator(".layout")).to_have_css("display", "grid")
        expect(page.locator("#welcome")).to_be_visible()
        expect(page.locator("#fileList")).to_be_empty()
        expect(page.locator("#pieces polygon")).to_have_count(0)
        expect(page.locator("#run")).to_be_disabled()
        page.locator("#pick").set_input_files(dict(name="order.json", mimeType="application/json",
                                                   buffer=json.dumps(DON).encode()))
        expect(page.locator("#filename")).to_have_text("order")
        for size in DON["order"]:
            page.locator("#previewSize").select_option(size)
            count = sum(piece["size"] == size for piece in DON["pieces"])
            expect(page.locator("#pieces polygon")).to_have_count(count)
            expect(page.locator("#pieceCaption")).to_contain_text(f"cỡ {size}")
        expect(page.locator("#run")).to_be_disabled()
        self.assertEqual(errors, [])

    @unittest.skipUnless(server.NEST, "Build nest to test fixed sheets")
    def test_shared_controls_for_sheets_and_orders(self):
        from checker import check as check_sheet

        self.file("order.json")
        self.solve()
        sheet = {"L": 60, "W": 30, "pieces": [
            {"id": "R", "quantity": 1, "vertices": [[0, 0], [40, 0], [40, 25], [0, 25]]}]}
        self.file("sheet.json", sheet)
        self.p("#configMenu").click()
        expect(self.p("#rotation option:checked")).to_have_text("Tự do")
        expect(self.p("#threads")).to_be_visible()
        expect(self.p("#max_sets")).to_be_hidden()
        self.page.keyboard.press("Escape")
        self.p("#seconds").fill("2")
        self.p("#run").click()
        expect(self.p("#best polygon")).to_have_count(1)
        self.assertTrue(check_sheet(sheet, json.loads(self.download("download")))["valid"])
        self.file("another.json", sheet)
        self.p("#selectAll").check()
        self.p("#run").click()
        expect(self.p("#batch")).to_contain_text("2 hợp lệ")
        with zipfile.ZipFile(io.BytesIO(self.download("download", binary=True))) as z:
            self.assertEqual(set(z.namelist()), {"sheet_output.json", "another_output.json"})
        self.p('.select-file[title="order.json"]').click()
        self.p("#configMenu").click()
        expect(self.p("#rotation option")).to_have_text([
            "Tự do", "Cùng hướng theo bộ", "Không xoay"])
        expect(self.p("#threads")).to_be_hidden()
        self.page.keyboard.press("Escape")
        expect(self.p("#seconds")).to_have_value("1")
        expect(self.p("#result")).to_be_visible()
        self.assertTrue(check(DON, json.loads(self.download("download")))["valid"])
        self.assertEqual(len(self.requests), 1)

    def test_marker_edit_and_export(self):
        self.shot("start")
        self.file(inp=dict(DON, extra="not a solver field"))
        self.p("#configMenu").click()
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
        expect(self.p("#editError")).to_contain_text("Thiếu 1 mảnh rập")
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
        self.p("#configMenu").click()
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
        self.assertIn("Định mức vải theo cỡ", html)
        self.assertNotIn("<x>", html)
        self.assertEqual(html.count("<figure>"), len(plans[0]["markers"]))
        self.assertEqual(html.count("<polygon "), len(plans[0]["placements"]))
        self.assertIn("<small>phút</small>", html)
        self.p("#theme").click()
        self.shot("dark")
        for width in [1050, 820, 600, 390, 320]:
            self.width_ok(width)
            if width == 390:
                self.shot("mobile")
        self.p("#configMenu").click()
        self.p("#clearLimits").click()
        self.p("#max_length_mm").fill("1")
        self.page.keyboard.press("Escape")
        self.p("#run").click()
        expect(self.p("#jobError")).to_be_visible(timeout=15_000)
        expect(self.p("#warnings")).to_contain_text("lần tính trước")
        self.assertEqual(json.loads(self.download("download")), plans[0])

    def test_edit_two_markers_without_losing_locks(self):
        # Numeric IDs are legal, including the same numeric ID in multiple sizes.
        order = dict(DON, pieces=[dict(p, id=4) for p in DON["pieces"]])
        self.file("numeric.json", order)
        self.p("#configMenu").click()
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
            expect(self.p("#lockCount")).to_contain_text("Đã khóa 1 mảnh")
            self.p("#closeEditor").click()
        self.shot("locked-markers")
        self.p("[data-choice='0']").click()
        self.assertEqual(json.loads(self.download("download")), first)

    def test_sample_selection_and_menus(self):
        samples = self.p("#fileList .select-file")
        names = sorted(path.name for path in (ROOT / "data/orders").glob("*.json"))
        self.p("#fileMenu").click()
        expect(self.p("#fileActions button")).to_have_text(["Mở tệp…", "Mở thư mục…"])
        with self.page.expect_file_chooser() as chooser:
            self.p("#openFolder").click()
        chooser.value.set_files(ROOT / "data/orders")
        expect(samples).to_have_count(len(names))
        expect(self.p("#fileActions")).to_be_hidden()
        self.assertEqual(sorted(samples.evaluate_all("rows => rows.map(row => row.title)")), names)
        samples.nth(1).click()
        expect(self.p("#filename")).to_have_text(samples.nth(1).get_attribute("title").removesuffix(".json"))
        expect(self.p(".file input:checked")).to_have_count(1)
        self.p(".file input").first.check()
        expect(self.p("#run")).to_contain_text("2 đơn")
        self.p("#selectAll").check()
        expect(self.p(".file input:checked")).to_have_count(len(names))
        self.p("#configMenu").click()
        self.p("#max_sets").fill("0")
        self.page.keyboard.press("Escape")
        expect(self.p("#options")).to_be_hidden()
        self.p("#run").click()
        expect(self.p("#max_sets")).to_be_visible()
        self.p("#clearLimits").click()
        self.page.keyboard.press("Escape")
        self.file()
        expect(samples).to_have_count(len(names) + 1)
        self.assertEqual(self.requests, [])

    def test_auto_single_size_and_files(self):
        expect(self.p("#samples")).to_have_count(0)
        self.p("#fileMenu").click()
        with self.page.expect_file_chooser() as chooser:
            self.p("#openFiles").click()
        chooser.value.set_files(ROOT / "data/orders/dev3-105-pcs.json")
        expect(self.p("#filename")).to_have_text("dev3-105-pcs")
        self.p("#configMenu").click()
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
        expect(self.p(".select-file")).to_have_text(["first.json", "second.json"])
        expect(self.p("#state")).to_be_empty()
        self.p("#selectAll").check()
        self.solve()
        expect(self.p("#state")).to_have_text("Đủ số lượng")
        expect(self.p(".select-file").first).to_contain_text("%")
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
