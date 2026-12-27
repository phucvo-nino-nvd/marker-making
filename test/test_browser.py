"""Browser-level smoke tests, private localhost only, no external page assets.

Run with PYTHONPATH=. python test/test_browser.py after installing
Playwright Chromium (or set CHROMIUM_PATH). WEB_EVIDENCE=1 also writes snapshots and downloads to
runs/web/ in a distinct directory for each run.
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

from checker import check
from frontend import server
from frontend.api import CuttingService


ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"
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
SHEET = {"L": 60, "W": 30, "pieces": [
    {"id": "R", "quantity": 1, "vertices": [[0, 0], [40, 0], [40, 25], [0, 25]]}]}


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
        cls.browser = cls.playwright.chromium.launch(
            args=["--disable-gpu"], executable_path=os.getenv("CHROMIUM_PATH"))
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
        self.p("#seconds[max]").wait_for(state="attached")
        expect(self.p("#welcome")).to_be_visible()
        expect(self.p("#fileList")).to_be_empty()
        expect(self.p("#run")).to_be_disabled()

    def configure_plan(self, seconds=1):
        self.p("#configBox > summary").click()
        self.p("#seconds").fill(str(seconds))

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
        return file.path().read_bytes() if binary else file.path().read_text(encoding="utf-8")

    def file(self, name="bo-rap.json", inp=DON):
        self.p("#pick").set_input_files(dict(name=name, mimeType="application/json",
                                           buffer=json.dumps(inp).encode()))
        expect(self.p("#filename")).to_have_text(name.removesuffix(".json"))

    def pick_sheet(self, name="sheet.json"):
        self.p("#pick").set_input_files(dict(name=name, mimeType="application/json",
                                             buffer=json.dumps(SHEET).encode()))
        expect(self.p("#files .fname", has_text=name)).to_have_text(name)

    def verify(self, value, verdict):
        with self.page.expect_file_chooser() as chooser:
            self.p("#verifyAgain" if self.p("#verify[open]").count() else "#verifyOpen").click()
        chooser.value.set_files(dict(name="ket-qua.json", mimeType="application/json", buffer=value.encode()))
        expect(self.p("#verdict")).to_contain_text(verdict)

    def solve(self):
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

    def test_order_preview_and_supported_options(self):
        expect(self.p("html")).to_have_attribute("lang", "vi")
        expect(self.p("#pieces polygon")).to_have_count(0)
        with self.page.expect_file_chooser() as chooser:
            self.p("#openWelcome").click()
        chooser.value.set_files(dict(name="order.json", mimeType="application/json",
                                     buffer=json.dumps(DON).encode()))
        expect(self.p("#filename")).to_have_text("order")
        expect(self.p("#run")).to_be_enabled()
        for size in DON["order"]:
            self.p("#previewSizes label", has_text=size).click()
            count = sum(piece["size"] == size for piece in DON["pieces"])
            expect(self.p("#pieces polygon")).to_have_count(count)
            expect(self.p("#pieceCaption")).to_contain_text(f"cỡ {size}")
            expect(self.p("#pieces figure", has_text="C&<1>")).to_have_count(count)
            expect(self.p("#pieces button.shape:visible")).to_have_count(count)
            expect(self.p('#pieces [data-angle=""][aria-pressed="true"]')).to_have_count(count)
        self.p("#configBox > summary").click()
        expect(self.p("[data-mode='any']")).to_be_visible()
        expect(self.p("#deepField")).to_be_hidden()
        expect(self.p("#device option[value=gpu]")).to_be_disabled()
        self.assertEqual(self.requests, [])

    def test_piece_angles_through_repack_and_export(self):
        self.file()
        self.configure_plan()
        self.p("#configBox > summary").click()
        shape = self.p("#pieces button.shape")
        auto = self.p('#pieces [data-angle=""]')
        zero = self.p('#pieces [data-angle="0"]')
        half = self.p('#pieces [data-angle="180"]')
        self.p("#previewSizes label", has_text="S").click()
        # A rectangle has the same outline after a half turn. The vertex
        # marker must rotate with it, even when the aspect ratio is extreme.
        expect(shape.locator("svg .first-vertex")).to_be_attached()
        shape.locator("polygon").click()
        expect(half).to_have_attribute("aria-pressed", "true")
        expect(shape.locator("svg")).to_have_css("transform", "matrix(-1, 0, 0, -1, 0, 0)")
        shape.press("Enter")
        expect(zero).to_have_attribute("aria-pressed", "true")
        expect(shape.locator("svg")).to_have_css("transform", "matrix(1, 0, 0, 1, 0, 0)")
        auto.click()
        expect(self.p("#clearAngles")).to_be_disabled()
        shape.click()
        self.p("#previewSizes label", has_text="L").click()
        expect(auto).to_have_attribute("aria-pressed", "true")
        zero.click()
        self.width_ok(360)
        self.page.set_viewport_size({"width": 1366, "height": 768})
        rules = [dict(size="S", piece_id="C&<1>", angle=180),
                 dict(size="L", piece_id="C&<1>", angle=0)]
        self.solve()
        self.assertEqual(self.requests[-1]["angles"], rules)
        self.p("#edit").click()
        expect(self.p("#angle")).to_be_disabled()
        expect(self.p("#turn")).to_be_disabled()
        expect(self.p("#presetNote")).to_be_visible()
        self.p("#editView").press("r")
        self.p("#pin").check()
        self.p("#repack").click()
        expect(self.p("#repack")).to_be_visible(timeout=15_000)
        expect(self.p("#saveEdit")).to_be_enabled()
        self.assertEqual(self.requests[-1]["angles"], rules)
        self.assertIn("constraints", self.requests[-1])
        self.p("#saveEdit").click()
        result = json.loads(self.download("download"))
        score = check(DON, result, angles=rules)
        self.assertTrue(score["valid"], score)
        self.assertEqual(score["angles"], [180 if pl["size"] == "S" else 0
                                           for pl in result["placements"]])
        self.verify(json.dumps(result), "Đạt")
        self.p("#closeVerify").click()
        self.p("#tabPieces").click()
        self.p("#previewSizes label", has_text="S").click()
        expect(half).to_have_attribute("aria-pressed", "true")
        zero.click()
        expect(self.p("#pending")).to_be_visible()
        self.verify(json.dumps(result), "Không đạt")
        self.p("#closeVerify").click()
        half.click()
        expect(self.p("#pending")).to_be_hidden()
        self.p("#clearAngles").click()
        expect(auto).to_have_attribute("aria-pressed", "true")
        self.p("#previewSizes label", has_text="L").click()
        expect(auto).to_have_attribute("aria-pressed", "true")

    def test_piece_angles_per_file_and_rotation_mode(self):
        self.file("first.json")
        self.p("#previewSizes label", has_text="S").click()
        self.p("#pieces button.shape").click()
        self.configure_plan()
        for mode in ("fixed", "set"):
            self.p("#rotation").select_option(mode)
            expect(self.p("#pieces button.shape")).to_have_count(0)
            expect(self.p("#clearAngles")).to_be_hidden()
        self.p("#rotation").select_option("free")
        expect(self.p('#pieces [data-angle="180"]')).to_have_attribute("aria-pressed", "true")
        self.p("#configBox > summary").click()
        self.file("second.json", dict(DON, W=275))
        expect(self.p("#clearAngles")).to_be_disabled()
        self.p("#selectAll").check()
        self.solve()
        requests = {r["input"]["W"]: r for r in self.requests}
        self.assertEqual(requests[175]["angles"], [dict(size="S", piece_id="C&<1>", angle=180)])
        self.assertNotIn("angles", requests[275])

    def test_any_angle_mode_is_separate_and_marked(self):
        self.file("any.json")
        self.configure_plan()
        self.solve()
        expect(self.p("#outside")).to_be_hidden()
        self.p("[data-mode='any']").click()
        self.p("#seconds").fill("3")
        self.solve()
        self.assertEqual(self.requests[-1]["rotation"], "any")
        self.assertNotIn("angles", self.requests[-1])
        expect(self.p("#outside")).to_be_visible()
        self.p("#edit").click()
        expect(self.p("#angleField")).to_be_hidden()
        self.p("#degrees").fill("37.5")
        self.p("#degrees").press("Tab")
        self.assertAlmostEqual(self.page.evaluate("editor.selected.angle"), 37.5)
        # The outline turns rigidly: every edge keeps its length.
        lengths = """p => p.map((v, i) => Math.hypot(v[0] - p[(i+1) % p.length][0], v[1] - p[(i+1) % p.length][1]))"""
        placed = self.page.evaluate("editor.selected.pl.vertices")
        source = self.page.evaluate("""editor.file.input.pieces.find(q => q.size === editor.selected.pl.size
            && q.id === editor.selected.pl.piece_id).vertices""")
        for a, b in zip(self.page.evaluate(lengths, placed), self.page.evaluate(lengths, source)):
            self.assertAlmostEqual(a, b, places=6)
        self.p("#undo").click()
        # The handle on the drawing turns the piece as well.
        before = self.page.evaluate("editor.selected.angle")
        box = self.p("#editView [data-turner]").bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        self.page.mouse.move(x, y)
        self.page.mouse.down()
        self.page.mouse.move(x + 60, y + 25, steps=6)
        self.page.mouse.up()
        self.assertNotAlmostEqual(self.page.evaluate("editor.selected.angle"), before)
        self.p("#undo").click()
        expect(self.p("#saveEdit")).to_be_enabled()
        self.p("#closeEditor").click()
        with self.page.expect_download() as d:
            self.p("#download").click()
        self.assertIn("ngoai-de", d.value.suggested_filename)
        plan = json.loads(d.value.path().read_text())
        self.assertTrue(check(DON, plan, rotation="any")["valid"])
        self.assertIn("Ngoài đề thi", self.download("report"))
        # The official modes stay as they were.
        self.p("#directions label", has_text="Tự do").click()
        self.solve()
        expect(self.p("#outside")).to_be_hidden()
        self.assertTrue(check(DON, json.loads(self.download("download")))["valid"])

    def test_any_angle_switch_inside_the_editor(self):
        self.file("switch.json")
        self.configure_plan()
        self.solve()
        official = json.loads(self.download("download"))
        self.p("#edit").click()
        expect(self.p("#freeAngle")).to_be_hidden()
        expect(self.p("#editView [data-turner]")).to_have_count(0)
        self.p("#anyAngle").check()
        expect(self.p("#freeAngle")).to_be_visible()
        expect(self.p("#editView [data-turner]")).to_have_count(1)
        # Give the piece room: one marker line may be packed tightly, so move it past the others.
        length = self.page.evaluate("editor.marker.length_mm")
        self.p("#posX").fill(str(length + 5))
        self.p("#posX").press("Tab")
        self.p("#degrees").fill("30")
        self.p("#degrees").press("Tab")
        expect(self.p("#saveEdit")).to_be_enabled()
        # The switch cannot go off while a piece sits at an odd angle.
        self.p("#anyAngle").click()
        expect(self.p("#anyAngle")).to_be_checked()
        self.p("#saveEdit").click()
        expect(self.p("#outside")).to_be_visible()
        expect(self.p("[data-choice='-1']")).to_contain_text("ngoài đề")
        with self.page.expect_download() as d:
            self.p("#download").click()
        self.assertIn("ngoai-de", d.value.suggested_filename)
        edited = json.loads(d.value.path().read_text())
        self.assertTrue(check(DON, edited, rotation="any")["valid"])
        self.assertFalse(check(DON, edited)["valid"])
        self.assertIn("Ngoài đề thi", self.download("report"))
        # The other plans still meet the brief.
        self.p("#choices [data-choice='0']").click()
        expect(self.p("#outside")).to_be_hidden()
        self.assertEqual(json.loads(self.download("download")), official)
        self.assertNotIn("Ngoài đề thi", self.download("report"))
        # Turned back to 0 degrees, the edit is official again.
        self.p("[data-choice='-1']").click()
        self.p("#edit").click()
        expect(self.p("#anyAngle")).to_be_checked()
        odd = self.page.evaluate("editor.parts.find(p => p.angle % 180).index")
        self.p("#part").select_option(str(odd))
        self.p("#degrees").fill("0")
        self.p("#degrees").press("Tab")
        expect(self.p("#saveEdit")).to_be_enabled()
        self.p("#anyAngle").uncheck()
        expect(self.p("#saveEdit")).to_be_enabled()
        self.p("#saveEdit").click()
        expect(self.p("#outside")).to_be_hidden()
        self.assertTrue(check(DON, json.loads(self.download("download")))["valid"])

    def test_round_navigation(self):
        self.p("nav a[href='/prelim']").click()
        expect(self.page).to_have_url(self.url + "/prelim")
        expect(self.p("nav a[aria-current=page]")).to_have_text("Vòng loại")
        expect(self.p("#run")).to_be_disabled()
        self.p("#configBox > summary").click()
        expect(self.p("#threads")).to_be_visible()
        expect(self.p("#max_sets")).to_have_count(0)
        self.page.goto(self.url + "/nesting")
        expect(self.p("nav a[aria-current=page]")).to_have_text("Vòng loại")
        self.p("nav a[href='/']").click()
        expect(self.p("nav a[aria-current=page]")).to_have_text("Kế hoạch cắt")
        expect(self.p("#threads")).to_have_count(0)
        expect(self.p("#sampleGrid [data-sample]").first).to_be_visible()

    def test_config_on_mobile(self):
        started = []
        self.page.on("request", lambda r: started.append(r.url) if r.method == "POST" else None)
        self.width_ok(320)
        for path, time_id, fixed_label in [("/", "#seconds", "một chiều"), ("/prelim", "#time", "Cố định")]:
            with self.subTest(path=path):
                if path == "/":
                    self.file()
                else:
                    self.page.goto(self.url + path)
                    self.pick_sheet()
                expect(self.p("#run")).to_be_enabled()
                toggle = self.p("details#configBox > summary")
                summary = toggle.locator("#configSummary")
                seconds = self.p(time_id)
                expect(summary).to_be_visible()
                expect(self.p("#configBox")).to_have_js_property("open", False)
                expect(seconds).to_be_hidden()
                expect(self.p("#rotation")).to_have_value("free")
                expect(summary).not_to_contain_text(fixed_label)
                self.width_ok(320)
                toggle.click()
                seconds.fill("17")
                expect(summary).to_contain_text("17 giây")
                self.p("#rotation").select_option("fixed")
                toggle.click()
                expect(seconds).to_be_hidden()
                expect(summary).to_contain_text(fixed_label)
                expect(summary).to_contain_text("17 giây")
                self.width_ok(320)
                toggle.click()
                expect(seconds).to_have_value("17")
                expect(self.p("#rotation")).to_have_value("fixed")
                self.width_ok(320)
                seconds.fill("0")
                toggle.click()
                expect(seconds).to_be_hidden()
                self.p("#run").click()
                expect(self.p("#configBox")).to_have_js_property("open", True)
                expect(seconds).to_have_attribute("aria-invalid", "true")
                expect(seconds).to_be_focused()
                self.assertEqual(started, [])

    @unittest.skipUnless(server.NEST, "Build nest to test fixed sheets")
    def test_prelim_single_sheet_and_batch(self):
        from solver._sheet import check as check_sheet

        self.p("nav a[href='/prelim']").click()
        self.pick_sheet()
        expect(self.p("#filename")).to_have_text("sheet.json")
        self.p("#configBox > summary").click()
        expect(self.p("#rotation")).to_have_value("free")
        self.p("#threads").fill("1")
        self.p("#time").fill("2")
        self.p("#configBox > summary").click()
        expect(self.p("#time")).to_be_hidden()
        self.p("#run").click()
        expect(self.p("#best polygon")).to_have_count(1)
        expect(self.p("#valid")).to_contain_text("Hợp lệ")
        self.assertTrue(check_sheet(SHEET, json.loads(self.download("download")))["valid"])
        expect(self.p("#stop")).to_be_disabled()
        self.pick_sheet("another.json")
        self.p("#selectAll").check()
        self.p("#run").click()
        expect(self.p("#batchCount")).to_have_text("Đã xử lý 2/2 tệp")
        with zipfile.ZipFile(io.BytesIO(self.download("download", binary=True))) as z:
            self.assertEqual(set(z.namelist()), {"sheet_output.json", "another_output.json"})
            for name in z.namelist():
                self.assertTrue(check_sheet(SHEET, json.loads(z.read(name)))["valid"])
        self.assertEqual(self.requests, [])

    def test_sample_selection_and_folder(self):
        names = sorted(path.name for path in (ROOT / "data/orders").glob("*.json"))
        cards = self.p("#sampleGrid [data-sample]")
        expect(cards).to_have_count(len(names))
        self.assertEqual(sorted(cards.evaluate_all("rows => rows.map(row => row.dataset.sample)")), names)
        cards.first.click()
        samples = self.p("#fileList .select-file")
        expect(samples).to_have_count(1)
        expect(self.p("#filename")).to_have_text(samples.first.get_attribute("title").removesuffix(".json"))
        self.p(".file .remove").click()
        expect(self.p("#welcome")).to_be_visible()
        with self.page.expect_file_chooser() as chooser:
            self.p("#openWelcomeFolder").click()
        chooser.value.set_files(ROOT / "data/orders")
        expect(samples).to_have_count(len(names))
        self.assertEqual(sorted(samples.evaluate_all("rows => rows.map(row => row.title)")), names)
        selected = samples.nth(1).locator("span").first.inner_text()
        samples.nth(1).click()
        expect(self.p("#filename")).to_have_text(selected.removesuffix(".json"))
        expect(self.p(".file input:checked")).to_have_count(1)
        self.p(".file input").first.check()
        expect(self.p("#run")).to_contain_text("2 đơn")
        self.p("#selectAll").check()
        expect(self.p(".file input:checked")).to_have_count(len(names))
        self.p("#configBox > summary").click()
        self.p("#max_sets").fill("0")
        self.p("#run").click()
        expect(self.p("#max_sets")).to_have_attribute("aria-invalid", "true")
        self.p("#clearLimits").click()
        self.file()
        expect(samples).to_have_count(len(names) + 1)
        self.assertEqual(self.requests, [])

    def test_marker_edit_and_export(self):
        self.shot("start")
        self.file(inp=dict(DON, extra="not a solver field"))
        self.configure_plan()
        self.p("input[value=marker]").check()
        self.p("#manualMix").check()
        self.p("#mixS").fill("2")
        expect(self.p("#mixM")).to_be_disabled()
        self.solve()
        self.assertNotIn("extra", self.requests[-1]["input"])
        self.assertNotIn("angles", self.requests[-1])
        self.assertEqual(self.requests[-1]["rotation"], "free")
        mix = {"S": 2, "L": 1}
        result = json.loads(self.download("download"))
        score = check(DON, result, mix=mix)
        self.assertTrue(score["valid"], score)
        self.assertEqual(len(result["placements"]), 5)
        expect(self.p("#view polygon")).to_have_count(5)
        self.verify(json.dumps(result), "Đạt")
        expect(self.p("#verifyChecks")).to_contain_text("Đúng phối cỡ")
        self.p("#closeVerify").click()
        self.p("#mixS").fill("1")
        self.verify(json.dumps(result), "Không đạt")
        self.p("#closeVerify").click()
        self.p("#mixS").fill("2")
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

    def test_indicators_checks_and_result_file(self):
        self.file("indicators.json")
        self.configure_plan()
        for key, value in LIMITS.items():
            self.p("#" + key).fill(str(value))
        self.solve()
        plan = json.loads(self.download("download"))
        score = check(DON, plan, limits=LIMITS)
        self.assertTrue(score["valid"], score)
        # Sets x layers = products, with the ordered quantities below.
        first = score["markers"][0]
        size, n = next((s, n) for s, n in first["mix"].items() if n)
        expect(self.p("#table tr[data-marker='0']")).to_contain_text(f"{n} × {first['layers']} = {n * first['layers']}")
        expect(self.p("#table .ordered .ok")).to_have_count(4)
        expect(self.p("#spreads .spread")).to_have_count(min(12, len(first["spreads"])))
        self.p("#bench").click()
        expect(self.p("#view svg")).to_have_attribute("viewBox", f"0 0 {LIMITS['max_length_mm']} {DON['W']}")
        self.p("#bench").click()
        self.p("#names").click()
        expect(self.p("#view .first-vertex").first).to_be_attached()
        self.p("#tabIndicators").click()
        rows = self.p("#indicatorTable tbody tr")
        expect(rows).to_have_count(8)
        for i in range(8):
            expect(rows.nth(i).locator("td").first).to_have_text(str(i + 1))
        expect(self.p("#checks li")).to_have_count(7)
        expect(self.p("#steps li")).to_have_count(6)
        for width in [1050, 600, 390, 320]:
            self.width_ok(width)
        self.page.set_viewport_size({"width": 1366, "height": 768})

        self.verify(json.dumps(plan), "Đạt")
        expect(self.p("#verifyChecks li")).to_have_count(7)
        expect(self.p("#verifyChecks")).to_contain_text("Đúng đơn hàng")
        self.verify(json.dumps(dict(plan, placements=plan["placements"][:-1])), "Không đạt")
        expect(self.p("#verifyChecks li")).to_have_count(0)
        self.verify("{", "lỗi cú pháp")
        self.p("#closeVerify").click()

        # A missing piece is outlined on the sheet and comes back in place.
        self.p("#tabResult").click()
        self.p("#edit").click()
        self.p("#detach").click()
        expect(self.p("#editView .missing")).to_have_count(1)
        expect(self.p("#editView .missing")).to_contain_text("thiếu!")
        expect(self.p("#setList .missing")).to_have_count(1)
        self.p("#detach").click()
        expect(self.p("#editView .missing")).to_have_count(0)
        expect(self.p("#saveEdit")).to_be_enabled()
        self.p("#turn").click()
        expect(self.p("#angle")).to_have_value("180")
        self.p("#closeEditor").click()

        # One marker: the suggested set counts are shown and can be edited.
        self.p("#clearLimits").click()
        self.p("input[value=marker]").check()
        self.solve()
        expect(self.p("#mixSuggested strong")).to_have_count(4)
        self.p("#useSuggested").click()
        expect(self.p("#manualMix")).to_be_checked()

    def test_custom_controls(self):
        self.file("controls.json")
        self.configure_plan()
        field = self.p(".stepper:has(#max_layers)")
        field.locator(".more").click()
        field.locator(".more").click()
        expect(self.p("#max_layers")).to_have_value("2")
        for _ in range(2):
            field.locator(".less").click()
        expect(self.p("#max_layers")).to_have_value("")  # back to automatic
        self.p("#max_sets").fill("0")
        self.p("#run").click()
        expect(self.p("#optionError")).to_contain_text("Số bộ tối đa")
        expect(self.p("#max_sets")).to_have_attribute("aria-invalid", "true")
        self.assertEqual(self.requests, [])
        self.p("#max_sets").fill("3")
        expect(self.p("#optionError")).to_be_hidden()
        self.solve()
        # The list follows the page and drives it, by mouse and by keyboard.
        marker = self.p(".select:has(#marker) .select-button")
        expect(marker).to_have_text("Sơ đồ 1")
        marker.click()
        self.p(".select-pop:popover-open li").nth(1).click()
        expect(self.p("#marker")).to_have_value("1")
        expect(marker).to_have_text("Sơ đồ 2")
        marker.press("ArrowDown")
        expect(marker).to_have_attribute("aria-expanded", "true")
        self.page.keyboard.press("Home")
        self.page.keyboard.press("Enter")
        expect(self.p("#marker")).to_have_value("0")
        expect(self.p("#table tr[data-marker='0']")).to_have_class("selected")
        self.p("#markerTabs [data-marker='1']").click()
        expect(marker).to_have_text("Sơ đồ 2")
        self.p("#replay").hover()
        expect(self.p(".tip")).to_have_text("Xem lại thứ tự xếp")
        self.p("#edit").click()
        self.p(".select:has(#part) .select-button").click()
        self.page.keyboard.press("Escape")
        expect(self.p("#editor")).to_be_visible()
        self.p("#closeEditor").click()

    def test_theme_tabs_and_dialogs(self):
        html = self.p("html")
        expect(html).to_have_attribute("data-theme", "light")
        self.p("#theme").click()
        expect(html).to_have_attribute("data-theme", "dark")
        self.page.reload()
        expect(html).to_have_attribute("data-theme", "dark")
        self.p("#theme").click()
        expect(html).to_have_attribute("data-theme", "light")
        for button, dialog, close in [("aboutOpen", "about", "closeAbout"), ("help", "guide", "closeHelp")]:
            self.p("#" + button).click()
            expect(self.p("#" + dialog)).to_be_visible()
            self.p("#" + close).click()
            expect(self.p("#" + dialog)).to_be_hidden()
        self.file("tabs.json")
        self.configure_plan()
        self.solve()
        self.p("#tabCompare").click()
        expect(self.p("#compareTable tbody tr").first).to_contain_text("Hiệu suất toàn đơn")
        self.shot("compare")
        self.p("#compareTable [data-choice='1']").click()
        expect(self.p("#result")).to_be_visible()
        expect(self.p("#choices [data-choice='1']")).to_have_attribute("aria-pressed", "true")
        self.p(".brand").click()
        expect(self.p("#welcome")).to_be_visible()
        self.p(".select-file", has_text="tabs.json").click()
        expect(self.p("#result")).to_be_visible()

    def test_order_options_report_and_limits(self):
        self.page.set_viewport_size({"width": 1280, "height": 720})
        self.file("ordre-<x>.json")
        self.configure_plan()
        for key, value in LIMITS.items():
            self.p("#" + key).fill(str(value))
        self.p("#rotation").select_option("set")
        self.p("#configBox > summary").press("Enter")
        expect(self.p("#seconds")).to_be_hidden()
        expect(self.p("#configSummary")).to_contain_text("Mỗi bộ một chiều")
        self.solve()
        expect(self.p("#choices button")).to_have_count(3)
        expect(self.p("#edit")).to_be_enabled()
        # The drawing and its controls should fit on a laptop before scrolling.
        expect(self.p("#view")).to_be_in_viewport(ratio=0.9)
        expect(self.p("#zoomButtons")).to_be_in_viewport()
        expect(self.p("#run")).to_be_in_viewport()
        expect(self.p("#choices .choice-values")).to_have_count(3)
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
        expect(self.p("#anyAngle")).not_to_be_checked()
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
        offline = Path(self.tmp.name) / "report.html"
        offline.write_text(html, encoding="utf-8")
        report = self.browser.new_page()
        try:
            report.context.set_offline(True)
            report.on("request", lambda req: self.errors.append("Report request " + req.url)
                      if req.url != offline.as_uri() else None)
            report.goto(offline.as_uri())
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
        self.p("#configBox > summary").click()
        self.p("#clearLimits").click()
        self.p("#max_length_mm").fill("1")
        self.p("#run").click()
        expect(self.p("#jobError")).to_be_visible(timeout=15_000)
        expect(self.p("#warnings")).to_contain_text("lần tính trước")
        self.assertEqual(json.loads(self.download("download")), plans[0])

    def test_long_marker_and_settings_change(self):
        self.file("long.json", dict(DON, W=40))
        self.configure_plan(seconds=2)
        self.p("input[value=marker]").check()
        self.p("#manualMix").check()
        self.p("#mixS").fill("11")
        self.p("#mixL").fill("0")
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
        self.configure_plan()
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
        self.p("#samples").select_option("dev3-105-pcs.json")
        expect(self.p("#filename")).to_have_text("dev3-105-pcs")
        self.configure_plan()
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
        expect(self.p("#anyAngle")).not_to_be_checked()
        self.p("#closeEditor").click()
        self.shot("auto")
        expect(self.p("#run")).to_be_in_viewport()
        expect(self.p("#max_layers")).to_have_attribute("placeholder", "1")

    def test_batch_and_early_stop(self):
        self.file("first.json")
        self.file("second.json", dict(DON, W=275, order={"S": 63, "L": 21}))
        expect(self.p(".select-file")).to_have_text(["first.json", "second.json"])
        expect(self.p("#state")).to_have_text("Sẵn sàng")
        self.p("#selectAll").check()
        self.configure_plan()
        self.p("#configBox > summary").click()
        expect(self.p("#seconds")).to_be_hidden()
        self.solve()
        self.assertEqual([request["seconds"] for request in self.requests], [1, 1])
        expect(self.p("#state")).to_have_text("Đúng đơn")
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
        self.configure_plan(seconds=20)
        self.p("#run").click()
        self.p("#stop").click()
        expect(self.p("#stop")).to_be_hidden()
        self.assertIn("Đã dừng", self.p("#state").inner_text())
        self.assertTrue(check(DON, json.loads(self.download("download")))["valid"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
