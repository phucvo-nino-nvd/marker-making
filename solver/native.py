import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path

LIB = Path(os.getenv("FINAL_LIB_DIR", Path(__file__).resolve().parent / "target" / "release"))
MODES = ("free_180", "per_set_one_way", "all_one_way")
DIGITS = 6


class InputError(ValueError):
    def __init__(self, *reasons):
        super().__init__("; ".join(reasons))
        self.reasons = list(reasons)


class Infeasible(Exception):
    def __init__(self, *reasons):
        super().__init__("; ".join(reasons))
        self.reasons = list(reasons)


def area(v):
    return abs(sum(v[i - 1][0] * v[i][1] - v[i][0] * v[i - 1][1] for i in range(len(v)))) / 2


def place(v, angle, tx, ty):
    s = -1 if angle == 180 else 1
    return [[round(tx + s * x, DIGITS), round(ty + s * y, DIGITS)] for x, y in v]


def pose(template, vertices, tol=0.01):
    if len(template) != len(vertices):
        return None
    for angle, s in ((0, 1), (180, -1)):
        tx, ty = vertices[0][0] - s * template[0][0], vertices[0][1] - s * template[0][1]
        if all(abs(tx + s * a[0] - b[0]) <= tol and abs(ty + s * a[1] - b[1]) <= tol for a, b in zip(template, vertices)):
            return angle, tx, ty
    return None


class Job:
    def __init__(self, data, mode, max_plies, max_sets, max_length, angle_locks, order=None):
        if not isinstance(data, dict):
            with open(data, encoding="utf-8") as f:
                data = json.load(f)
        bad = []
        if mode not in MODES:
            bad.append(f"unknown orientation mode {mode!r}")
        for n, v, whole in (("max_plies", max_plies, True), ("max_sets", max_sets, True), ("max_length", max_length, False)):
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0 or (whole and v != int(v))):
                bad.append(f"{n} must be a positive {'integer' if whole else 'number'}")
        if not isinstance(data.get("W"), (int, float)) or data["W"] <= 0:
            bad.append("W must be a positive number")
        self.order_map = {s: n for s, n in (order or data.get("order") or {}).items() if n}
        if not self.order_map:
            bad.append("nothing to cut: the order is empty")
        for s, n in self.order_map.items():
            if isinstance(n, bool) or not isinstance(n, int) or n < 0:
                bad.append(f"quantity of size {s} must be a non-negative integer")
        for p in data.get("pieces", []):
            v = p.get("vertices", [])
            if len(v) < 3 or area(v) <= 0:
                bad.append(f"piece {p.get('size')}/{p.get('id')} has no area")
            if isinstance(p.get("quantity"), bool) or not isinstance(p.get("quantity"), int) or p["quantity"] < 1:
                bad.append(f"piece {p.get('size')}/{p.get('id')}: quantity must be a positive integer")
        self.sizes = list(self.order_map)
        self.pieces = [p for p in data.get("pieces", []) if p.get("size") in self.sizes]
        keys = [(p["size"], p["id"]) for p in self.pieces]
        for k in {k for k in keys if keys.count(k) > 1}:
            bad.append(f"piece {k[0]}/{k[1]} is listed twice")
        for s in self.sizes:
            if not any(p["size"] == s for p in self.pieces):
                bad.append(f"size {s} is ordered but has no pattern pieces")
        self.angle_locks = [dict(a) for a in angle_locks or ()]
        for a in self.angle_locks:
            if a.get("angle") not in (0, 180):
                bad.append(f"angle lock on {a.get('piece_id')}: angle must be 0 or 180")
            if not any(p["id"] == a.get("piece_id") and a.get("size", p["size"]) == p["size"] for p in data.get("pieces", [])):
                bad.append(f"angle lock on unknown piece {a.get('size', '*')}/{a.get('piece_id')}")
        if self.angle_locks and mode != "free_180":
            bad.append("angle locks per piece need orientation mode free_180")
        if bad:
            raise InputError(*bad)
        self.data, self.mode, self.W = data, mode, data["W"]
        self.max_plies, self.max_sets = max_plies and int(max_plies), max_sets and int(max_sets)
        self.max_length = max_length
        self.order = [self.order_map[s] for s in self.sizes]
        self.areas = [sum(area(p["vertices"]) * p["quantity"] for p in self.pieces if p["size"] == s) for s in self.sizes]
        self.pcs = max(sum(p["quantity"] for p in self.pieces if p["size"] == s) for s in self.sizes)
        ids = {s: {p["id"] for p in self.pieces if p["size"] == s} for s in self.sizes}
        every = set().union(*ids.values())
        self.alerts = [f"size {s}: pattern has no piece {', '.join(sorted(map(str, every - i)))} that other sizes have" for s, i in ids.items() if every - i]

    def limits(self):
        return {"mode": self.mode, "max_plies": self.max_plies, "max_sets": self.max_sets, "max_length": self.max_length}

    def rots(self, piece, set_index, set_angle=None):
        if self.mode == "all_one_way":
            return 1
        if self.mode == "per_set_one_way":
            return 2 if (set_index % 2 == 1 if set_angle is None else set_angle == 180) else 1
        m = 3
        for a in self.angle_locks:
            if a["piece_id"] == piece["id"] and a.get("size", piece["size"]) == piece["size"] and a.get("set_id", set_index + 1) == set_index + 1:
                m &= 2 if a["angle"] == 180 else 1
        return m

    def items(self, ratio):
        sets = [z for z, n in zip(self.sizes, ratio) for _ in range(n)]
        return [(i, s, self.rots(p, s)) for s, z in enumerate(sets) for i, p in enumerate(self.pieces) if p["size"] == z for _ in range(p["quantity"])]

    def impossible(self):
        out = []
        for p in self.pieces:
            xs, ys = zip(*p["vertices"])
            if max(ys) - min(ys) > self.W:
                out.append(f"piece {p['size']}/{p['id']} is wider than the fabric")
            if self.max_length and max(xs) - min(xs) > self.max_length:
                out.append(f"piece {p['size']}/{p['id']} is longer than the table")
        for s, a in zip(self.sizes, self.areas):
            if self.max_length and a > self.max_length * self.W:
                out.append(f"one set of size {s} needs at least {a / self.W:.0f} mm even at 100% fill, table is {self.max_length:.0f} mm")
        return out


class Core:
    def __init__(self, job, threads, seed, stop=None):
        self.stop = stop
        self.job, self.ids, self.is_ready = job, {}, False
        self.log = tempfile.TemporaryFile("w+")
        exe = LIB / "marker-nest"
        self.p = subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True)
        self._send(f"{job.W} {job.mode} {threads} {seed} 0.85 0.1 {job.max_length or 0} {len(job.pieces)}",
                   *(f"{len(p['vertices'])} " + " ".join(f"{float(x)!r} {float(y)!r}" for x, y in p["vertices"]) for p in job.pieces))

    def __enter__(self):
        if self.stop:
            self.done = threading.Event()
            self.watcher = threading.Thread(target=self._watch, daemon=True)
            self.watcher.start()
        return self

    def _watch(self):
        while not self.done.wait(.1):
            if self.stop():
                self.p.kill()
                return

    def __exit__(self, *_):
        if self.stop:
            self.done.set()
            self.watcher.join()
        try:
            self._send("QUIT")
            self.p.wait(10)
        except Exception:
            self.p.kill()
            self.p.wait()
        for f in (self.p.stdin, self.p.stdout, self.log):
            try:
                f.close()
            except OSError:
                pass

    def _send(self, *lines):
        self.p.stdin.write("\n".join(lines) + "\n")
        self.p.stdin.flush()

    def _line(self):
        l = self.p.stdout.readline()
        if not l:
            raise RuntimeError(f"nesting core stopped (exit code {self.p.wait()})")
        return l.split()

    def ready(self):
        if not self.is_ready:
            self.is_ready = self._line() == ["READY"]

    def add(self, key, items):
        if key not in self.ids:
            self.ids[key] = k = len(self.ids)
            self._send(f"MARK {k} {len(items)}", *(f"{i[0]} {i[1]} {i[2]} " + (f"1 {int(i[3][0] == 180)} {i[3][1]:.9f} {i[3][2]:.9f}" if len(i) > 3 else "0") for i in items))
        return self.ids[key]

    def marker(self, ratio, variant=0):
        return self.add((ratio, variant), self.job.items(ratio))

    def start_from(self, m, poses):
        self.ready()
        self._send(f"INIT {m}", *(f"{int(a == 180)} {x:.9f} {y:.9f}" for a, x, y in poses))
        return float(self._line()[1]) >= 0

    def feasible(self, markers, seconds):
        self.ready()
        self._send(f"FEAS {seconds:.3f} {len(markers)} " + " ".join(map(str, markers)))
        return {int(k): (float(L) >= 0, float(t)) for k, L, t in (self._line() for _ in markers)}

    def nest(self, markers, seconds):
        self.ready()
        self._send(f"NEST {seconds:.3f} {len(markers)} " + " ".join(map(str, markers)))
        return {int(k): (float(L) if float(L) >= 0 else None) for k, L in (self._line() for _ in markers)}

    def race(self, plans, seconds):
        self.ready()
        self._send(f"RACE {seconds:.3f} {len(plans)}", *(f"{len(p)} " + " ".join(f"{m} {c}" for m, c in p) for p in plans))
        self._line()

    def placements(self, m):
        self._send(f"GET {m}")
        out = []
        for _ in range(int(self._line()[0])):
            t, s, r, x, y = self._line()
            p = self.job.pieces[int(t)]
            out.append({"set_id": int(s) + 1, "size": p["size"], "piece_id": p["id"], "vertices": place(p["vertices"], 180 if r == "1" else 0, float(x), float(y))})
        return out
