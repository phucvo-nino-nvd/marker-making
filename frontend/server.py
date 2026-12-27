import base64
import hashlib
import hmac
import io
import json
import os
import shutil
import signal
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

from frontend.api import CuttingService, JOB_TTL, STATIC
from perf.gap import require_gap
from solver._sheet import check, set_area

PORT = int(os.environ.get("PORT", 8000))
# Fixed sheets need the 1 mm build. The default Cargo target belongs to orders.
SHEET_BINARIES = (ROOT / "solver/target-train/release/nest", ROOT / "solver/bin/nest")
NEST = Path(os.environ["NEST"]) if os.environ.get("NEST") else next((p for p in SHEET_BINARIES if p.is_file()), None)
_workspace = tempfile.TemporaryDirectory(prefix="nest-ui-")
WORK = Path(_workspace.name)
cutting = CuttingService(WORK)
TICK = 0.1
# Set these when other people can reach the server (see script/host.sh).
PASSWORD = os.environ.get("PASSWORD", "")
MAX_PARALLEL = int(os.environ.get("MAX_PARALLEL", 64))
MAX_THREADS = int(os.environ.get("MAX_THREADS", 64))
MAX_SECONDS = 600
MAX_BODY = 64 << 20
GPU_AVAILABLE = (
    os.getenv("IU_CUDA") == "1"
    and os.getenv("IU_CUDA_UUID", "").startswith("GPU-")
    and os.getenv("CUDA_VISIBLE_DEVICES") == os.getenv("IU_CUDA_UUID")
    and bool(os.getenv("IU_CUDA_GATES"))
    and os.access(Path(os.environ["IU_CUDA_GATES"]) / "0", os.R_OK | os.W_OK)
)
DEFAULT_DEVICE = "gpu" if GPU_AVAILABLE else "cpu"

lock = threading.Lock()
jobs = {}
settings = {"parallel": 1}


def output(j):
    return j["dir"] / "output.json"


def rescore(j):
    out = output(j)
    if out.exists() and j["mtime"] != (mtime := out.stat().st_mtime):
        j["mtime"], j["score"] = mtime, check(j["inp"], json.loads(out.read_text()))


def sheet_solver():
    # Validate only on sheet requests so a missing build never blocks finals.
    if NEST is None:
        raise ValueError("Missing fixed-sheet nest")
    require_gap(NEST, 1)
    return NEST


def launch(j):
    # A rebuild or a replaced NEST can change the binary while a job is queued.
    binary = sheet_solver()
    output(j).unlink(missing_ok=True)
    (j["dir"] / "input.json").write_text(json.dumps(j["inp"]))
    cmd = [binary, j["dir"] / "input.json", output(j), "--time-limit", str(j["time"]), "--threads", str(j["threads"])]
    if j["rotation"] != "free":
        cmd.extend(["--rotation", j["rotation"]])
    env = os.environ.copy()
    if j["device"] == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = ""
        env.pop("IU_CUDA_UUID", None)
    j["proc"] = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    j.update(state="running", start=time.monotonic(), end=None, score={}, mtime=None)


def halt(j):
    if j["state"] == "running":
        j["proc"].terminate()
        j["proc"].wait()
        rescore(j)
    if j["state"] in ("running", "queued"):
        j.update(state="stopped", end=time.monotonic())


def schedule(stop=None):
    while stop is None or not stop.is_set():
        cutting.tick()
        with lock:
            for name, j in list(jobs.items()):
                if j["state"] == "running" and j["proc"].poll() is not None:
                    j.update(state="done" if j["proc"].returncode == 0 else "failed", end=time.monotonic())
                    rescore(j)
                if j["end"] is not None and time.monotonic() - j["end"] > JOB_TTL:
                    del jobs[name]
                    shutil.rmtree(j["dir"], ignore_errors=True)
            running = sum(j["state"] == "running" for j in jobs.values())
            for j in jobs.values():
                if running >= settings["parallel"]:
                    break
                if j["state"] == "queued":
                    try:
                        launch(j)
                    except (ValueError, OSError) as exc:
                        j.update(state="failed", end=time.monotonic())
                        print(f"Fixed-sheet job failed: {exc}", file=sys.stderr)
                    else:
                        running += 1
        time.sleep(TICK)


def enqueue(files, seconds, threads, device, rotation):
    if device not in ("cpu", "gpu") or rotation not in ("free", "fixed", "set"):
        raise ValueError("Thiết bị hoặc hướng xoay không hợp lệ.")
    if device == "gpu" and not GPU_AVAILABLE:
        raise ValueError("Máy chủ này chưa hỗ trợ tăng tốc bằng GPU.")
    for name, inp in files.items():
        assert isinstance(inp, dict) and inp["L"] > 0 and inp["W"] > 0 and inp["pieces"], f"{name} không phải tệp rập hợp lệ."
    for name, inp in files.items():
        if name in jobs:
            halt(jobs.pop(name))
        d = WORK / hashlib.sha1(name.encode()).hexdigest()[:16]
        d.mkdir(exist_ok=True)
        upper = int(inp["L"] * inp["W"] // set_area(inp))
        jobs[name] = dict(inp=inp, dir=d, time=seconds, threads=threads, device=device, rotation=rotation,
                          upper=upper, state="queued", start=None, end=None, score={}, mtime=None)


def summary(j):
    if j["state"] == "running":
        rescore(j)
    elapsed = None if j["start"] is None else (j["end"] or time.monotonic()) - j["start"]
    s = j["score"]
    return {"state": j["state"], "elapsed": elapsed, "time": j["time"], "upper": j["upper"],
            "device": j["device"], "rotation": j["rotation"],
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

    def allowed(self):
        """HTTP Basic auth with any user name. Always true when no password is set."""
        if not PASSWORD:
            return True
        try:
            scheme, _, value = self.headers.get("Authorization", "").partition(" ")
            given = base64.b64decode(value).partition(b":")[2] if scheme.lower() == "basic" else b""
        except ValueError:
            given = b""
        if hmac.compare_digest(given, PASSWORD.encode()):
            return True
        self.reply(401)
        return False

    def reply(self, code, body=b"", kind="application/json", *, cache=False):
        self.send_response(code)
        if code == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="Resonance"')
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "public, max-age=86400" if cache and not PASSWORD else "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def file(self, path, kind, *, cache=False):
        try:
            self.reply(200, path.read_bytes(), kind, cache=cache)
        except FileNotFoundError:
            self.reply(404)

    def job_file(self, q, leaf, kind):
        j = jobs.get(q.get("name", [""])[0])
        if j is None:
            return self.reply(404)
        self.file(j["dir"] / leaf, kind)

    def do_GET(self):
        if not self.allowed():
            return
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path in STATIC or url.path.startswith(("/api/", "/assets/")):
            return cutting.get(self, url.path, q)
        elif url.path == "/output.json":
            self.job_file(q, "output.json", "application/json")
        elif url.path == "/status":
            with lock:
                body = {"cpus": os.cpu_count(), "gpu": GPU_AVAILABLE, "jobs": {name: summary(j) for name, j in jobs.items()}}
            self.reply(200, json.dumps(body).encode())
        else:
            self.reply(404)

    def do_POST(self):
        if not self.allowed():
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self.reply(400, '{"error":"Kích thước yêu cầu không hợp lệ."}'.encode())
        if not 0 <= length <= MAX_BODY:
            return self.reply(413, '{"error":"Tệp quá lớn."}'.encode())
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path.startswith("/api/"):
            return cutting.post(self, url.path, self.rfile.read(length))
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
            sheet_solver()
        except ValueError as exc:
            print(f"Fixed-sheet solver unavailable: {exc}", file=sys.stderr)
            return self.reply(503, json.dumps({"error": "Vòng loại cần bản nest có khe 1 mm. Hãy chạy ./script/setup.sh và kiểm tra biến NEST."}).encode())
        try:
            files = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            with lock:
                parallel = min(MAX_PARALLEL, max(1, int(q["parallel"][0])))
                enqueue(files, max(1.0, min(MAX_SECONDS, float(q["time"][0]))), min(MAX_THREADS, max(1, int(q["threads"][0]))),
                        q.get("device", [DEFAULT_DEVICE])[0], q.get("rotation", ["free"])[0])
                settings["parallel"] = parallel
        except Exception as exc:
            return self.reply(400, json.dumps({"error": f"{type(exc).__name__}: {exc}"}).encode())
        self.reply(200)


if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.signal(signal.SIGTERM, signal.default_int_handler)  # stop running jobs on kill too
    stop = threading.Event()
    worker = threading.Thread(target=schedule, args=(stop,), daemon=True)
    try:
        with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as http:
            worker.start()
            print(f"open http://localhost:{http.server_port}  (solver: {NEST or 'cutting plans only'})", flush=True)
            http.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        stop.set()
        if worker.is_alive():
            worker.join()
        try:
            cutting.close()
            with lock:
                for j in jobs.values():
                    halt(j)
        finally:
            _workspace.cleanup()
