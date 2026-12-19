import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from checker import check, set_area

PORT = int(os.environ.get("PORT", 8000))
NEST = next((p for p in (ROOT / "solver/bin/nest", ROOT / "solver/target/release/nest") if p.exists()), None)
WORK = Path(tempfile.mkdtemp(prefix="nest-ui-"))
TICK = 0.3

ASSETS = {
    "/pixel-license.txt": "text/plain",
    "/village.png": "image/png",
    "/snowman.svg": "image/svg+xml",
    "/workshop.css": "text/css",
    "/village.css": "text/css",
    "/workshop.js": "text/javascript",
    "/village.js": "text/javascript",
    "/replay.js": "text/javascript",
}

lock = threading.Lock()
jobs = {}
settings = {"parallel": 1}


def output(j):
    return j["dir"] / "output.json"


def rescore(j):
    out = output(j)
    if out.exists() and j["mtime"] != (mtime := out.stat().st_mtime):
        j["mtime"], j["score"] = mtime, check(j["inp"], json.loads(out.read_text()))


def launch(j):
    output(j).unlink(missing_ok=True)
    (j["dir"] / "input.json").write_text(json.dumps(j["inp"]))
    cmd = [NEST, j["dir"] / "input.json", output(j), "--time-limit", str(j["time"]), "--threads", str(j["threads"])]
    j["proc"] = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    j.update(state="running", start=time.monotonic(), end=None, score={}, mtime=None)


def halt(j):
    if j["state"] == "running":
        j["proc"].terminate()
        j["proc"].wait()
        rescore(j)
    if j["state"] in ("running", "queued"):
        j.update(state="stopped", end=time.monotonic())


def schedule():
    while True:
        with lock:
            for j in jobs.values():
                if j["state"] == "running" and j["proc"].poll() is not None:
                    j.update(state="done" if j["proc"].returncode == 0 else "failed", end=time.monotonic())
                    rescore(j)
            running = sum(j["state"] == "running" for j in jobs.values())
            for j in jobs.values():
                if running >= settings["parallel"]:
                    break
                if j["state"] == "queued":
                    launch(j)
                    running += 1
        time.sleep(TICK)


def enqueue(files, seconds, threads):
    for name, inp in files.items():
        assert isinstance(inp, dict) and inp["L"] > 0 and inp["W"] > 0 and inp["pieces"], f"{name}: not an instance"
    for name, inp in files.items():
        if name in jobs:
            halt(jobs.pop(name))
        d = WORK / hashlib.sha1(name.encode()).hexdigest()[:16]
        d.mkdir(exist_ok=True)
        upper = int(inp["L"] * inp["W"] // set_area(inp))
        jobs[name] = dict(inp=inp, dir=d, time=seconds, threads=threads, upper=upper, state="queued", start=None, end=None, score={}, mtime=None)


def summary(j):
    if j["state"] == "running":
        rescore(j)
    elapsed = None if j["start"] is None else (j["end"] or time.monotonic()) - j["start"]
    s = j["score"]
    return {"state": j["state"], "elapsed": elapsed, "time": j["time"], "upper": j["upper"],
            "n": s.get("n"), "valid": s.get("valid"), "utilization": s.get("utilization"), "WA": s.get("WA")}


def bundle(names):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in names:
            j = jobs.get(name)
            if j and j["score"].get("valid") and output(j).exists():
                z.write(output(j), Path(name).stem + "_output.json")
    return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def reply(self, code, body=b"", kind="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def file(self, path, kind):
        try:
            self.reply(200, path.read_bytes(), kind)
        except FileNotFoundError:
            self.reply(404)

    def job_file(self, q, leaf, kind):
        j = jobs.get(q.get("name", [""])[0])
        if j is None:
            return self.reply(404)
        self.file(j["dir"] / leaf, kind)

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path in {"/", "/index.html", "/how-to-play", "/puzzle", "/compare", "/demo", "/timeline", "/checks", "/solver", "/letter"}:
            page = (HERE / "index.html").read_bytes().replace(b'<html lang="en">', b'<html lang="en" data-server>', 1)
            self.reply(200, page, "text/html; charset=utf-8")
        elif url.path == "/solve":
            self.file(HERE / "solver.html", "text/html; charset=utf-8")
        elif url.path == "/sample.json":
            self.file(ROOT / "data/train/set_000531.json", "application/json")
        elif url.path in ASSETS:
            self.file(HERE / url.path[1:], ASSETS[url.path])
        elif url.path == "/output.json":
            self.job_file(q, "output.json", "application/json")
        elif url.path == "/status":
            with lock:
                body = {"cpus": os.cpu_count(), "jobs": {name: summary(j) for name, j in jobs.items()}}
            self.reply(200, json.dumps(body).encode())
        else:
            self.reply(404)

    def do_POST(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path == "/outputs.zip":
            names = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            with lock:
                body = bundle(names)
            return self.reply(200, body, "application/zip")
        if url.path == "/stop":
            with lock:
                names = q.get("name") or list(jobs)
                for name in names:
                    if name in jobs:
                        halt(jobs[name])
            return self.reply(200)
        if url.path != "/run":
            return self.reply(404)
        try:
            files = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            with lock:
                settings["parallel"] = max(1, int(q["parallel"][0]))
                enqueue(files, float(q["time"][0]), int(q["threads"][0]))
        except Exception as exc:
            return self.reply(400, json.dumps({"error": f"{type(exc).__name__}: {exc}"}).encode())
        self.reply(200)


if __name__ == "__main__":
    if NEST is None:
        sys.exit("build the solver first: ./build.sh")
    threading.Thread(target=schedule, daemon=True).start()
    print(f"open http://localhost:{PORT}  (solver: {NEST.relative_to(ROOT)})", flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        with lock:
            for j in jobs.values():
                halt(j)
