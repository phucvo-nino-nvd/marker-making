"""Local, cancellable Cutting Plan jobs. An opaque token scopes each download."""
from __future__ import annotations

import json
import math
import os
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from urllib.parse import unquote

from checker import Checker, check
from solver.cutting.solver import validate_request

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PUBLIC = ROOT / "data" / "orders"
SAMPLES = {p.name: p for p in sorted(PUBLIC.glob("*.json")) if not p.is_symlink()}
STATIC = {
    "/": ("finals.html", "text/html"),
    "/prelim": ("prelim.html", "text/html"),
    "/finals.js": ("finals.js", "text/javascript"),
    "/finals-report.js": ("finals-report.js", "text/javascript"),
    "/finals.css": ("finals.css", "text/css"),
    "/tokens.css": ("tokens.css", "text/css"),
    "/ui.js": ("ui.js", "text/javascript"),
    "/ui.css": ("ui.css", "text/css"),
    "/favicon.ico": ("assets/favicon.png", "image/png"),
}
STATIC["/nesting"] = STATIC["/prelim"]
ASSET_TYPES = {".webp": "image/webp", ".png": "image/png", ".woff2": "font/woff2", ".txt": "text/plain"}
JOB_TTL = 7200


def static_file(handler, route):
    asset = route.startswith("/assets/")
    if asset:
        name = unquote(route[1:])
        kind = ASSET_TYPES.get(Path(name).suffix.lower())
    else:
        name, kind = STATIC[route]
    root = HERE / "assets" if name.startswith("assets/") else HERE
    if not kind or ".." in Path(name).parts:
        return handler.reply(404)
    try:
        path = (HERE / name).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            return handler.reply(404)
    except (OSError, RuntimeError, ValueError):
        return handler.reply(404)
    if kind.startswith("text/"):
        kind += "; charset=utf-8"
    return handler.file(path, kind, cache=asset)


@cache
def sample_details(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    sizes, width = data["order"], data["W"]
    if (type(width) not in (float, int) or not math.isfinite(width) or width <= 0
            or not sizes or any(type(n) is not int or n < 0 for n in sizes.values())):
        raise ValueError("Thông tin đơn hàng không hợp lệ.")
    return dict(products=sum(sizes.values()), width=width, sizes=sizes,
                pieces=len({p["id"] for p in data["pieces"]}))


def sample_catalogue():
    details = []
    for name, path in SAMPLES.items():
        try:
            details.append(dict(name=name, **sample_details(path)))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
            continue  # A malformed sample must not block other orders or uploads.
    return sorted(details, key=lambda item: (item["products"], item["name"]))


def reply(handler, status, data):
    handler.reply(status, json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"))


def failure(handler, code, message):
    reply(handler, code, {"error": str(message)})


@dataclass
class Job:
    work: Path
    seconds: float
    device: str
    created: float
    state: str = "queued"
    version: int = 0
    mtime: int = 0
    started: float | None = None
    end: float | None = None
    proc: subprocess.Popen | None = None
    error: str | None = None

    @property
    def path(self):
        return self.work / "response.json"

    def info(self):
        try:
            stamp = self.path.stat().st_mtime_ns
        except FileNotFoundError:
            stamp = 0
        if stamp and stamp != self.mtime:
            self.version += 1
            self.mtime = stamp
        return dict(state=self.state, version=self.version,
                    elapsed_s=(self.end or time.monotonic()) - self.created, error=self.error)

    def start(self):
        env = os.environ.copy()
        env.pop("PASSWORD", None)
        env.pop("TUNNEL_TOKEN", None)
        # A cancelled worker can leave temporary marker inputs behind.
        # Put them in its job directory so normal expiry also cleans them.
        env["TMPDIR"] = str(self.work.resolve())
        if self.device == "cpu":
            env["CUDA_VISIBLE_DEVICES"] = ""
            env.pop("IU_CUDA_UUID", None)
        with (self.work / "error.txt").open("wb") as error:
            self.proc = subprocess.Popen(
                [sys.executable, "-m", "solver.cutting", self.work / "request.json", self.path, "--request"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=error, cwd=ROOT,
                env=env, start_new_session=True)
        self.started = time.monotonic()
        self.state = "running"

    def finish(self, state, error=None):
        self.state, self.error, self.end = state, error, time.monotonic()

    def cancel(self):
        if self.state not in ("queued", "running"):
            return
        # Only terminate the isolated child session for this token.
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                try:
                    self.proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                    self.proc.wait()
            except ProcessLookupError:
                self.proc.wait()
        self.finish("stopped")

    def poll(self):
        code = self.proc.poll()
        if code is not None:
            if code == 0 and self.path.exists():
                self.finish("done")
            else:
                detail = (self.work / "error.txt").read_text(errors="replace").strip().splitlines()
                message = detail[-1][:500] if code == 2 and detail else "Chương trình tính toán đã dừng đột ngột."
                self.finish("failed", message)
        elif time.monotonic() - self.started > self.seconds + 10:
            self.cancel()
            self.finish("failed", "Đã hết thời gian chờ. Kết quả hợp lệ gần nhất vẫn được giữ lại.")


class CuttingService:
    def __init__(self, work):
        self.work = work
        from solver.cutting import portfolio
        capacity = len(portfolio.slots()) if portfolio.ready() and not portfolio.rust_only() else 2
        self.parallel = min(max(1, capacity), max(1, int(os.getenv("CUTTING_PARALLEL", "2"))))
        self.max_seconds = max(1, int(os.getenv("CUTTING_WEB_SECONDS", "3600")))
        self.jobs = {}
        self.lock = threading.RLock()
        self.gpu = False

    def tick(self):
        with self.lock:
            for token, job in list(self.jobs.items()):
                if job.state == "running":
                    job.poll()
                if job.end and time.monotonic()-job.end > JOB_TTL:
                    del self.jobs[token]
                    shutil.rmtree(job.work, ignore_errors=True)
            free = self.parallel - sum(j.state == "running" for j in self.jobs.values())
            for job in self.jobs.values():
                if free <= 0:
                    break
                if job.state == "queued":
                    try:
                        job.start()
                    except OSError:
                        job.finish("failed", "Không thể khởi chạy chương trình tính toán.")
                    else:
                        free -= 1

    def close(self):
        with self.lock:
            for job in self.jobs.values():
                job.cancel()

    def enqueue(self, req):
        _, order, mix = validate_request(req)
        seconds = req.get("seconds", 15)
        device = req.get("device", "cpu")
        if seconds > self.max_seconds:
            raise ValueError(f"Máy chủ cho phép chạy tối đa {self.max_seconds} giây.")
        if device == "gpu" and not self.gpu:
            raise ValueError("Máy chủ chưa hỗ trợ GPU khi lập kế hoạch cắt.")
        # HTTP resource guards. They do not change the user's order or mix.
        if (mix and sum(n*c for n, c in zip(mix, order.counts)) > 10000
                or any(c > 10000 for c in order.counts)
                or sum(order.demand) > 10**7):
            raise ValueError("Yêu cầu vượt quá khả năng xử lý của máy chủ.")
        token = secrets.token_urlsafe(24)
        with self.lock:
            if sum(job.end is None for job in self.jobs.values()) >= 64:
                return None
            job = Job(self.work / token, seconds, device, time.monotonic())
            job.work.mkdir(mode=0o700)
            (job.work / "request.json").write_text(json.dumps(req, allow_nan=False))
            self.jobs[token] = job
        return token

    def get(self, handler, route, query):
        if route in STATIC or route.startswith("/assets/"):
            return static_file(handler, route)
        if route == "/api/info":
            samples = sample_catalogue()
            return reply(handler, 200, dict(gpu=self.gpu, max_parallel=self.parallel,
                                            max_seconds=self.max_seconds, sample_info=samples,
                                            samples=[s["name"] for s in samples],
                                            any_rotation=True, any_angles=False,
                                            angle_presets=True, large_sets=False))
        if route == "/api/sample":
            path = SAMPLES.get(query.get("name", [""])[0])
            if path:
                return handler.file(path, "application/json")
        if route in ("/api/job", "/api/result"):
            with self.lock:
                job = self.jobs.get(query.get("id", [""])[0])
                if job:
                    if route == "/api/job":
                        data = job.info()
                    else:
                        data = job.path
                else:
                    data = None
            if data is not None:
                if isinstance(data, Path):
                    if not data.is_file():
                        return failure(handler, 404, "Chưa có kết quả hợp lệ.")
                    return handler.file(data, "application/json")
                return reply(handler, 200, data)
        failure(handler, 404, "Không tìm thấy yêu cầu.")

    def post(self, handler, route, body):
        try:
            req = json.loads(body)
            if not isinstance(req, dict):
                raise ValueError("Yêu cầu phải là một đối tượng JSON.")
            if route in ("/api/plan", "/api/check"):
                # This option is absent from solver.cutting and checker.check.
                # Never let the UI mistake an ignored setting for an enforced one.
                if req.get("large_sets"):
                    raise ValueError("Máy chủ chưa hỗ trợ chế độ ghép nhiều bộ.")
            if route == "/api/plan":
                token = self.enqueue(req)
                if not token:
                    return failure(handler, 429, "Hàng đợi đã đầy. Vui lòng thử lại sau.")
                return reply(handler, 202, dict(id=token))
            if route == "/api/cancel":
                with self.lock:
                    job = self.jobs.get(req.get("id"))
                    if job:
                        job.cancel()
                if job:
                    return reply(handler, 200, job.info())
            if route == "/api/check":
                mix = req.get("mix") if req.get("task") == "marker" else None
                if req.get("task") == "marker" and mix is None:
                    raise ValueError("Nhập số bộ từng cỡ để kiểm tra sơ đồ này.")
                settings = dict(rotation=req.get("rotation", "free"), limits=req.get("limits"),
                                mix=mix, constraints=req.get("constraints"), elapsed_s=req.get("elapsed_s", 0))
                if "angles" in req:
                    # Malformed presets are request errors (400). A valid preset
                    # violated by the placement is a failed check (200).
                    checker = Checker(req.get("input"), cache=False)
                    checker.angle_rules(req["angles"], settings["rotation"])
                    score = checker.check(req.get("result"), angles=req["angles"], **settings)
                else:
                    score = check(req.get("input"), req.get("result"), **settings)
                return reply(handler, 200, score)
        except (TypeError, ValueError, ArithmeticError, LookupError, RecursionError) as exc:
            return failure(handler, 400, str(exc)[:500])
        failure(handler, 404, "Không tìm thấy yêu cầu.")
