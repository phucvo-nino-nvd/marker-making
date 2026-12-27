"""Round trip against a private, ephemeral HTTP server and real worker processes."""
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

from frontend import server
from frontend.finals_api import FinalService, JOB_TTL
from final_checker import check


def sample():
    return {"W": 140, "order": {"S": 31, "L": 17}, "pieces": [
        {"id": "A", "size": s, "quantity": n, "vertices": [[-2,3],[w,3],[w,h],[-2,h]]}
        for s, w, h, n in [("S", 50, 38, 2), ("L", 61, 40, 1)]
    ]}


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = TemporaryDirectory()
        cls.service = FinalService(Path(cls.tmp.name))
        cls.service.parallel = 1
        cls.service.gpu = False
        # A fresh checkout can exercise sample loading without organizer data.
        fixture = Path(__file__).with_name("fixtures") / "one-size.json"
        samples = patch.dict("frontend.finals_api.SAMPLES", {fixture.name: fixture})
        samples.start()
        cls.addClassCleanup(samples.stop)
        cls.patches = patch.multiple(server, PASSWORD="", finals=cls.service)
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

    def test_six_hundred_second_budget(self):
        with patch.dict(os.environ, {"FINAL_WEB_SECONDS":"3600"}):
            self.assertEqual(FinalService(self.service.work).max_seconds,600)
        with patch.dict(os.environ, {"FINAL_WEB_SECONDS":"90"}):
            self.assertEqual(FinalService(self.service.work).max_seconds,90)
        self.req("/api/plan",dict(input=sample(),seconds=600.01),400)

    def run_job(self, body):
        receipt = self.req("/api/plan", body, 202)
        if body.get("rotation") == "any":
            self.assertTrue(receipt["outside_brief"])
            self.assertEqual(receipt["rotation"], "any")
        job = receipt["id"]
        start = time.monotonic()
        while time.monotonic() - start < 15:
            status = self.req("/api/job?id="+job)
            if status["state"] in ("done", "failed", "stopped"):
                self.assertEqual(status["state"], "done", status)
                self.assertGreater(status["version"], 0)
                return self.req("/api/result?id="+job)
            time.sleep(.04)
        self.fail("worker timeout")

    def test_sample_and_legacy_contract(self):
        info = self.req("/api/info")
        self.assertFalse(info["gpu"])
        self.assertIn("one-size.json", info["samples"])
        self.assertEqual(self.req("/api/sample?name=one-size.json")["order"], {"M":105})
        self.req("/api/sample?name=../README.md", status=404)
        self.assertIn("jobs", self.req("/status"))
        self.assertIn(b"Resonance", self.req("/prelim"))
        self.assertIn(b"Resonance", self.req("/"))
        self.req("/api/result?id=unknown",status=404)
        for body in ({"input": {}}, {"input":sample(),"seconds":0},
                     {"input":sample(),"device":"gpu"}, {"input":sample(),"rotation":"90"},
                     {"input":sample(),"limits":{"max_sets": True}}):
            self.assertTrue(self.req("/api/plan",body,400)["error"])

    def test_static_assets_cache_auth_and_late_files(self):
        with TemporaryDirectory() as folder, patch("frontend.finals_api.HERE", Path(folder)):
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
            (root / "secret.txt").write_text("private")
            (root / "assets/link.txt").symlink_to(root / "secret.txt")
            (root / "assets/subdir").symlink_to(root)
            (root / "assets/file.py").write_text("private")
            for path in ("../secret.txt", "%2E%2E/secret.txt", "link.txt", "subdir/secret.txt",
                         "file.py", "%00.txt", "fonts", ""):
                with self.subTest(path=path):
                    self.req("/assets/" + path, status=404)

    def test_sample_details_and_deep_mode_availability(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"FINAL_LIB_DIR": folder}):
            path = Path(folder)
            files = {name: path / name for name in ("big.json", "small.json")}
            files["big.json"].write_text(json.dumps(sample()))
            files["small.json"].write_text(json.dumps(dict(sample(), order={"S": 1})))
            with patch.dict("frontend.finals_api.SAMPLES", files, clear=True):
                info = self.req("/api/info")
                self.assertEqual(info["samples"], ["small.json", "big.json"])
                self.assertEqual(info["sample_info"], [
                    dict(name="small.json", products=1, sizes={"S": 1}, width=140, pieces=1),
                    dict(name="big.json", products=48, sizes={"S": 31, "L": 17}, width=140, pieces=1)])
                self.assertFalse(info["large_sets"])
                self.assertFalse(info["any_rotation"])
                self.assertFalse(info["any_angles"])
                (path / "strip").touch()
                self.assertFalse(self.req("/api/info")["large_sets"])
                (path / "librows.so").touch()
                with patch.object(Path, "read_text", side_effect=AssertionError("cache miss")):
                    self.assertTrue(self.req("/api/info")["large_sets"])
                self.assertFalse(self.req("/api/info")["any_rotation"])
                (path / "turn").touch()
                self.assertTrue(self.req("/api/info")["any_rotation"])
                self.assertTrue(self.req("/api/info")["any_angles"])
                (path / "strip").unlink()
                self.assertFalse(self.req("/api/info")["large_sets"])

    def test_any_rotation_marker_and_locked_edit(self):
        req = dict(input=sample(), task="marker", mix={"S": 1}, rotation="any", seconds=.65)
        answer = self.run_job(req)
        self.assertEqual(answer["rotation"], "any")
        self.assertTrue(answer["outside_brief"])
        result = answer["candidates"][0]["result"]
        self.assertTrue(self.req("/api/check", dict(req, result=result))["valid"])
        lock = dict(marker_id=1, set_id=1, size="S", piece_id="A", copy=0, angle=37.5, x=4, y=6)
        edit = dict(req, initial=result, constraints=[lock], target_marker=1)
        updated = self.run_job(edit)["candidates"][0]["result"]
        score = self.req("/api/check", dict(edit, result=updated))
        self.assertTrue(score["valid"], score)
        self.assertEqual(score["rotation"], "any")
        self.assertTrue(score["outside_brief"])
        self.assertAlmostEqual(score["angles"][0], 37.5)
        self.assertFalse(self.req("/api/check", dict(req, result=updated, rotation="free"))["valid"])
        for route in ("/api/plan", "/api/check"):
            bad_rule = dict(req, angles=[dict(piece_id="A", angle=360)], result=result)
            self.assertIn("360°", self.req(route, bad_rule, 400)["error"])
        self.req("/api/plan", dict(edit, constraints=[dict(lock, angle=360)]), 400)

    def test_any_angle_presets_on_web(self):
        rules = [dict(piece_id="A", size="S", angle=90), dict(piece_id="A", size="L", angle=37.5)]
        for task, mix in (("order", None), ("marker", {"S": 1, "L": 1})):
            req = dict(input=sample(), rotation="any", angles=rules, task=task, mix=mix, seconds=.55)
            out = self.run_job(req)
            self.assertEqual(len(out["candidates"]), 3 if task == "order" else 1)
            for c in out["candidates"]:
                payload = dict(req, result=c["result"])
                score = self.req("/api/check", payload)
                self.assertTrue(score["valid"], score)
                for row, angle in zip(c["result"]["placements"], score["angles"]):
                    self.assertAlmostEqual(angle, 90 if row["size"] == "S" else 37.5)
                wrong = dict(payload, angles=[dict(rules[1], angle=38)])
                self.assertFalse(self.req("/api/check", wrong)["valid"])
        too_wide = dict(req, input=dict(sample(), W=50))
        self.assertRegex(self.req("/api/plan", too_wide, 400)["error"], "A.*khổ vải.*90°")

    def test_any_rotation_order_fallback(self):
        req = dict(input=sample(), task="order", rotation="any", seconds=.7, limits=dict(max_sets=1))
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"FINAL_LIB_DIR": folder}):
            response = self.run_job(req)
        self.assertTrue(response["outside_brief"])
        self.assertIn("0° và 180°", " ".join(response["warnings"]))
        self.assertEqual(len(response["candidates"]), 3)
        for c in response["candidates"]:
            self.assertTrue(self.req("/api/check", dict(req, result=c["result"]))["valid"])
            self.assertTrue(set(c["score"]["angles"]) <= {0, 180})

    def test_angles_and_deep_mode_on_web(self):
        rule = dict(piece_id="A", size=None, angle=180)
        req = dict(input=sample(), task="order", rotation="free", seconds=1, angles=[rule],
                   large_sets=True, limits=dict(max_sets=1, max_layers=1))
        out = self.run_job(req)
        self.assertIn("nén theo hàng", " ".join(out["warnings"]))
        self.assertEqual(len(out["candidates"]), 3)
        for c in out["candidates"]:
            actual = self.req("/api/check", dict(req, result=c["result"]))
            self.assertTrue(actual["valid"], actual)
            self.assertEqual(set(actual["angles"]), {180})
        wrong = self.req("/api/check", dict(req, result=c["result"], angles=[dict(rule, angle=0)]))
        self.assertFalse(wrong["valid"])
        self.assertIn("A", wrong["errors"][0])
        for change in (dict(rotation="set"), dict(angles=[rule, dict(rule, size="S")]),
                       dict(angles=[dict(rule, piece_id="missing")]), dict(angles=[dict(rule, angle=False)])):
            for route in ("/api/check", "/api/plan"):
                self.assertTrue(self.req(route, dict(req, **change), 400)["error"])
        marker = dict(req, task="marker", mix={"S": 1})
        one = self.run_job(marker)
        self.assertFalse(one["warnings"])
        edit = dict(marker, initial=one["candidates"][0]["result"], target_marker=1,
                    angles=[dict(rule, angle=0)])
        updated = self.run_job(edit)
        self.assertFalse(updated["warnings"])
        self.assertEqual(updated["candidates"][0]["score"]["angles"], [0, 0])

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

    def test_shutdown_deletes_workspace(self):
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=sig), TemporaryDirectory() as tmp:
                env = dict(os.environ, TMPDIR=tmp, PORT="0", PASSWORD="")
                with subprocess.Popen([sys.executable, server.__file__], env=env,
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
