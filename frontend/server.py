import hashlib
import io
import json
import math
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

CPUS = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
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
    if out.exists() and j["mtime"] != (mtime := out.stat().st_mtime_ns):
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
                    try:
                        rescore(j)
                    except (ValueError, KeyError, ArithmeticError, TypeError, OSError):
                        j.update(state="failed", score={})
            active = [j for j in jobs.values() if j["state"] == "running"]
            running = len(active)
            available = CPUS - sum(j["threads"] for j in active)
            for j in jobs.values():
                if running >= settings["parallel"]:
                    break
                if j["state"] == "queued":
                    if j["threads"] > available:
                        break
                    try:
                        launch(j)
                    except OSError:
                        j.update(state="failed", score={})
                        continue
                    running += 1
                    available -= j["threads"]
        time.sleep(TICK)


def enqueue(files, seconds, threads):
    if not isinstance(files, dict) or not files or not 1 <= seconds <= 600 or not 1 <= threads <= 64:
        raise ValueError("Select files and use 1–600 seconds and 1–64 threads.")
    bounds = {}
    for name, inp in files.items():
        if not name or "/" in name or "\\" in name or not isinstance(inp, dict) or not inp.get("pieces"):
            raise ValueError("Expected named instance files.")
        if not all(math.isfinite(inp[k]) and inp[k] > 0 for k in ("L","W")):
            raise ValueError(f"{name}: invalid sheet dimensions")
        a = set_area(inp)
        if not math.isfinite(a) or a <= 0:
            raise ValueError(f"{name}: invalid set area")
        bounds[name] = int(inp["L"] * inp["W"] // a)
    for name, inp in files.items():
        if name in jobs:
            halt(jobs.pop(name))
        d = WORK / hashlib.sha1(name.encode()).hexdigest()[:16]
        d.mkdir(exist_ok=True)
        upper = bounds[name]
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
                body = {"cpus": CPUS, "jobs": {name: summary(j) for name, j in jobs.items()}}
            self.reply(200, json.dumps(body).encode())
        else:
            self.reply(404)

    def do_POST(self):
        if self.headers.get("Origin") not in (None, f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return self.reply(403)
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
                parallel = int(q["parallel"][0])
                if not 1 <= parallel <= 64:
                    raise ValueError("Use 1–64 parallel runs.")
                threads = int(q["threads"][0])
                if min(len(files), parallel) * threads > CPUS:
                    raise ValueError(f"Reduce threads or workers to fit {CPUS} available CPUs.")
                enqueue(files, float(q["time"][0]), threads)
                settings["parallel"] = parallel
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
