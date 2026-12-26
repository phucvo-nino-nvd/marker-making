"""Round trip against a private, ephemeral HTTP server and real worker processes."""
import copy
import json
import os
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
from frontend.finals_api import FinalService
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
            if "application/json" in r.headers.get("Content-Type", ""):
                return json.loads(text)
            return text

    def test_six_hundred_second_budget(self):
        with patch.dict(os.environ, {"FINAL_WEB_SECONDS":"3600"}):
            self.assertEqual(FinalService(self.service.work).max_seconds,600)
        with patch.dict(os.environ, {"FINAL_WEB_SECONDS":"90"}):
            self.assertEqual(FinalService(self.service.work).max_seconds,90)
        self.req("/api/plan",dict(input=sample(),seconds=600.01),400)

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
