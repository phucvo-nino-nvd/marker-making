"""Round trip against a private, ephemeral HTTP server and real worker processes."""
import base64
import copy
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from checker import check
from frontend import server
from frontend.api import JOB_TTL, CuttingService
from solver.cutting.nest import order_binary


def sample():
    return {"W": 140, "order": {"S": 31, "L": 17}, "pieces": [
        {"id": "A", "size": s, "quantity": n, "vertices": [[-2,3],[w,3],[w,h],[-2,h]]}
        for s, w, h, n in [("S", 50, 38, 2), ("L", 61, 40, 1)]
    ]}


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        cls.service = CuttingService(Path(cls.tmp.name))
        cls.service.parallel = 1
        cls.service.gpu = False
        cls.patches = patch.multiple(server, PASSWORD="", cutting=cls.service)
        cls.patches.start()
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
        cls.http.server_close()
        cls.loop.join()
        cls.service.close()
        cls.patches.stop()
        cls.tmp.cleanup()

    def req(self, path, body=None, status=200):
        data = json.dumps(body).encode() if body is not None else None
        try:
            r = urlopen(Request(self.url+path, data=data), timeout=10)
        except HTTPError as e:
            r = e
        with r:
            text = r.read()
            self.assertEqual(r.code, status, text[:300])
            if text and "application/json" in r.headers.get("Content-Type", ""):
                return json.loads(text)
            return text

    def run_job(self, body):
        job = self.req("/api/plan", body, 202)["id"]
        start = time.monotonic()
        while time.monotonic() - start < 15:
            status = self.req("/api/job?id="+job)
            if status["state"] in ("done", "failed", "stopped"):
                self.assertEqual(status["state"], "done", status)
                self.assertGreater(status["version"], 0)
                return self.req("/api/result?id="+job)
            time.sleep(.04)
        self.fail("worker timeout")

    def test_fixed_sheet_requires_1mm_only_on_sheet_requests(self):
        url = "/run?time=1&threads=1&parallel=1"
        name = "wrong-gap.json"
        body = {name: {"W": 30, "L": 60, "pieces": [
            {"id": "R", "quantity": 1, "vertices": [[0, 0], [40, 0], [40, 25], [0, 25]]}]}}
        with patch.object(server, "NEST", None):
            self.assertIn("1 mm", self.req(url, body, status=503)["error"])
            self.assertIn("samples", self.req("/api/info"))
        binary = Path(self.tmp.name) / "nest"
        with patch.multiple(server, NEST=binary, jobs={}, settings={"parallel": 1}, WORK=Path(self.tmp.name)), \
                patch("perf.gap.subprocess.check_output", return_value="0\n") as probe:
            self.assertIn("1 mm", self.req(url, body, status=503)["error"])
            self.assertEqual(probe.call_args.args[0], [binary, "--print-gap-mm"])
            self.assertNotIn(name, server.jobs)
            self.assertIn("samples", self.req("/api/info"))
            # A good build can be replaced before the scheduler starts the job.
            probe.return_value = "1\n"
            self.req(url, body)
            self.assertEqual(server.jobs[name]["state"], "queued")
            probe.return_value = "0\n"
            with self.assertRaisesRegex(ValueError, "Expected gap 1 mm"):
                server.launch(server.jobs[name])

    def test_samples_and_nesting(self):
        info = self.req("/api/info")
        self.assertFalse(info["gpu"])
        self.assertIn("dev3-105-pcs.json", info["samples"])
        self.assertEqual(info["samples"], [s["name"] for s in info["sample_info"]])
        self.assertEqual(self.req("/api/sample?name=dev3-105-pcs.json")["order"], {"M":105})
        self.req("/api/sample?name=../README.md", status=404)
        self.assertIn("jobs", self.req("/status"))
        nesting = self.req("/nesting")
        self.assertIn(b"Resonance", nesting)
        self.assertEqual(nesting, self.req("/prelim"))
        self.assertIn(b"/status", nesting)
        self.assertIn(b"/run?", nesting)
        page = self.req("/")
        self.assertNotEqual(nesting, page)
        self.assertIn(b'id="editor"', page)
        for path in ("/finals.js", "/finals-report.js", "/finals.css", "/tokens.css", "/ui.js", "/ui.css"):
            self.assertIn(path.encode(), page)
            self.assertTrue(self.req(path))
        self.assertEqual(self.req("/assets/favicon.png"), self.req("/favicon.ico"))
        self.req("/api/result?id=unknown",status=404)
        for body in ({"input": {}}, {"input":sample(),"seconds":0},
                     {"input":sample(),"device":"gpu"}, {"input":sample(),"rotation":"90"},
                     {"input":sample(),"limits":{"max_sets": True}}):
            self.assertTrue(self.req("/api/plan",body,400)["error"])

    def test_static_files_cache_auth_and_paths(self):
        with TemporaryDirectory() as folder, patch("frontend.api.HERE", Path(folder)):
            root = Path(folder)
            (root / "assets/fonts").mkdir(parents=True)
            paths = {"assets/test.webp": "image/webp", "assets/favicon.png": "image/png",
                     "assets/fonts/font.woff2": "font/woff2", "assets/fonts/OFL.txt": "text/plain",
                     "tokens.css": "text/css", "finals-report.js": "text/javascript",
                     "favicon.ico": "image/png"}
            for path, mime in paths.items():
                with self.subTest(path=path):
                    if path != "favicon.ico":
                        self.req("/" + path, status=404)
                        (root / path).write_bytes(path.encode())
                    with urlopen(self.url + "/" + path, timeout=3) as response:
                        suffix = "; charset=utf-8" if mime.startswith("text/") else ""
                        self.assertEqual(response.headers["Content-Type"], mime + suffix)
                        cache = "public, max-age=86400" if path.startswith("assets/") else "no-store"
                        self.assertEqual(response.headers["Cache-Control"], cache)
                        expected = "assets/favicon.png" if path == "favicon.ico" else path
                        self.assertEqual(response.read(), expected.encode())
                    with patch.object(server, "PASSWORD", "test-password"):
                        self.req("/" + path, status=401)
                        token = base64.b64encode(b"user:test-password").decode("ascii")
                        request = Request(self.url + "/" + path, headers={"Authorization": "Basic " + token})
                        with urlopen(request, timeout=3) as response:
                            self.assertEqual(response.headers["Cache-Control"], "no-store")
                            self.assertEqual(response.read(), expected.encode())
            (root / "secret.txt").write_text("private")
            (root / "assets/link.txt").symlink_to(root / "secret.txt")
            (root / "assets/subdir").symlink_to(root)
            (root / "assets/file.py").write_text("private")
            for path in ("../secret.txt", "%2E%2E/secret.txt", "link.txt", "subdir/secret.txt",
                         "file.py", "%00.txt", "fonts", ""):
                with self.subTest(path=path):
                    self.req("/assets/" + path, status=404)

    def test_catalogue_and_cutting_options(self):
        with TemporaryDirectory() as folder:
            files = {name: Path(folder) / name for name in ("big.json", "small.json", "invalid.json")}
            files["big.json"].write_text(json.dumps(sample()))
            files["small.json"].write_text(json.dumps(dict(sample(), order={"S": 1})), encoding="utf-8-sig")
            files["invalid.json"].write_text("invalid")
            with patch.dict("frontend.api.SAMPLES", files, clear=True):
                info = self.req("/api/info")
                self.assertEqual(info["samples"], ["small.json", "big.json"])
                self.assertEqual(info["sample_info"], [
                    dict(name="small.json", products=1, sizes={"S": 1}, width=140, pieces=1),
                    dict(name="big.json", products=48, sizes={"S": 31, "L": 17}, width=140, pieces=1)])
                self.assertIs(info["angle_presets"], True)
                self.assertIs(info["any_rotation"], True)
                for flag in ("any_angles", "large_sets"):
                    self.assertFalse(info[flag])
        rule = dict(size="S", piece_id="A", angle=180)
        for route in ("/api/plan", "/api/check"):
            for option in (dict(rotation="any", angles=[rule]), dict(large_sets=True), dict(angles=None),
                           dict(angles=[dict(piece_id="A", angle=180)]), dict(angles=[dict(rule, angle=False)]),
                           dict(angles=[dict(rule, angle=90)]), dict(angles=[dict(rule, size="M")]),
                           dict(angles=[rule, rule]), dict(angles=[rule], rotation="fixed"),
                           dict(angles=[rule], rotation="set")):
                with self.subTest(route=route, option=option):
                    self.assertTrue(self.req(route, dict(input=sample(), **option), 400)["error"])

    @unittest.skipUnless(order_binary().is_file(), "Build the 0 mm order binary")
    def test_default_order_worker_runs_rust_and_exports_only_the_plan(self):
        req = dict(input=sample(), rotation="free", task="order", device="cpu", seconds=2)
        report = self.run_job(req)
        self.assertEqual(report["engine"], "nest")
        self.assertGreater(report["nest_trials"], 0)
        self.assertGreater(report["nest_markers"], 0)
        for candidate in report["candidates"]:
            self.assertEqual(set(candidate["result"]), {"markers", "placements"})
            self.assertLessEqual(candidate["nest_used"], len(candidate["result"]["markers"]))
            self.assertTrue(self.req("/api/check", dict(req, result=candidate["result"]))["valid"])

    def test_angle_presets_round_trip(self):
        rules = [dict(size="S", piece_id="A", angle=180), dict(size="L", piece_id="A", angle=0)]
        req = dict(input=sample(), rotation="free", task="marker", mix={"S": 1, "L": 1},
                   angles=rules, seconds=.3)
        report = self.run_job(req)
        self.assertEqual(report["engine"], "cutting")
        self.assertEqual(report["nest_trials"], 0)
        result = report["candidates"][0]["result"]
        score = self.req("/api/check", dict(req, result=result))
        self.assertTrue(score["valid"], score)
        self.assertEqual(set(result), {"markers", "placements"})
        self.assertEqual(score["angles"], [180 if p["size"] == "S" else 0 for p in result["placements"]])
        self.assertEqual(score, self.req("/api/check", dict(req, angles=[], result=result)))
        # Reversing the vertex offsets around this rectangle's centre leaves
        # its footprint unchanged. Only the preset should make the check fail.
        piece = next(p for p in result["placements"] if p["size"] == "S")
        a, b, c, d = piece["vertices"]
        piece["vertices"] = [c, d, a, b]
        self.assertTrue(self.req("/api/check", dict(req, angles=[], result=result))["valid"])
        failed = self.req("/api/check", dict(req, result=result))
        self.assertFalse(failed["valid"])
        self.assertIn("góc đặt trước 180°", failed["errors"][0])

    def test_cutting_web_limits(self):
        with patch.dict(os.environ, {"CUTTING_WEB_SECONDS": "3600", "CUTTING_PARALLEL": "3"}):
            service = CuttingService(self.service.work)
            self.assertEqual(service.max_seconds, 3600)
            self.assertIn(service.parallel, (1, 2))
        info = self.req("/api/info")
        self.assertEqual(info["max_seconds"], self.service.max_seconds)
        self.assertEqual(info["max_parallel"], self.service.parallel)
        self.req("/api/plan", dict(input=sample(), seconds=info["max_seconds"] + 1), 400)

    def test_expiry_removes_only_finished_jobs(self):
        with self.service.lock:
            token = self.service.enqueue(dict(input=sample()))
            job = self.service.jobs[token]
            job.cancel()
            job.end -= JOB_TTL + 1
            self.service.tick()
            self.assertFalse(job.work.exists())
            self.assertTrue(self.service.work.exists())
            self.assertNotIn(token, self.service.jobs)

    @unittest.skipUnless(os.name == "posix", "Worker process groups require POSIX signals")
    def test_shutdown_deletes_workspace(self):
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(sig=sig), TemporaryDirectory() as tmp:
                env = dict(os.environ, TMPDIR=tmp, PORT="0", PASSWORD="")
                with subprocess.Popen([sys.executable, "-B", server.__file__], env=env,
                                      stdout=subprocess.PIPE, text=True) as proc:
                    try:
                        url = proc.stdout.readline().split()[1].replace("localhost", "127.0.0.1")
                        body = json.dumps(dict(input=sample(), seconds=10)).encode()
                        with urlopen(Request(url + "/api/plan", data=body), timeout=5) as response:
                            token = json.load(response)["id"]
                        work, = Path(tmp).glob("nest-ui-*")
                        self.assertTrue((work / token / "request.json").exists())
                        proc.send_signal(sig)
                        self.assertEqual(proc.wait(timeout=5), 0)
                        self.assertFalse(work.exists())
                    finally:
                        if proc.poll() is None:
                            proc.kill()

    def test_single_export_edit_and_lock(self):
        req = dict(input=sample(), rotation="free", task="marker", mix={"S":1,"L":1},
                   seconds=.3, limits={"max_layers":1,"max_sets":2})
        reply = self.run_job(req)
        result = reply["candidates"][0]["result"]
        score = self.req("/api/check",dict(req, result=result))
        self.assertTrue(score["valid"], score)
        self.assertEqual(score["products"], 2)
        self.assertEqual(set(result), {"markers","placements"})
        missing = copy.deepcopy(result)
        missing["placements"].pop(0)
        self.assertFalse(self.req("/api/check",dict(req, result=missing))["valid"])
        rule = dict(marker_id=1,set_id=1,size="S",piece_id="A",copy=1,angle=180,x=9,y=5)
        edit = dict(req,initial=result, constraints=[rule],target_marker=1)
        updated = self.run_job(edit)["candidates"][0]["result"]
        actual = self.req("/api/check", dict(edit, result=updated))
        self.assertTrue(actual["valid"], actual)
        self.assertEqual(actual["angles"][1], 180)
        self.assertAlmostEqual(min(x for x,y in updated["placements"][1]["vertices"]), 9)

    def test_order_manual_limits(self):
        req = dict(input=sample(),rotation="set",seconds=.6,
                   limits={"max_layers":5, "max_sets":3, "max_length_mm":160})
        out = self.run_job(req)
        self.assertEqual(out["engine"], "cutting")
        self.assertEqual(out["limits"], req["limits"])
        self.assertEqual(out["best"],0)
        self.assertEqual(len(out["candidates"]),3)
        scores, plans = [], set()
        for c in out["candidates"]:
            s = check(req["input"], c["result"], rotation="set", limits=req["limits"])
            self.assertTrue(s["valid"], s)
            self.assertEqual(s["products"], 48)
            plans.add(json.dumps(c["result"], sort_keys=True))
            scores.append(s["utilization_pct"])
        self.assertEqual(len(plans),3)
        self.assertEqual(scores, sorted(scores,reverse=True))

    def test_cancel_only_owned_job(self):
        a = self.req("/api/plan",dict(input=sample(),seconds=30),202)
        b = self.req("/api/plan",dict(input=sample(),seconds=30),202)
        self.assertEqual(self.req("/api/cancel",b)["state"],"stopped")
        self.assertNotEqual(self.req("/api/job?id="+a["id"])["state"],"stopped")
        self.req("/api/cancel",a)
        self.req("/api/cancel",{"id":"missing"},404)


if __name__ == "__main__":
    unittest.main()
