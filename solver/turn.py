"""Stream one warm marker from the optional continuous-rotation solver."""
from __future__ import annotations

import os
import select
import subprocess
import time
from pathlib import Path

import orjson

from . import native


def binary():
    return Path(os.getenv("FINAL_LIB_DIR", native.LIB)) / "turn"


def improve(order, placements, angles, length, seconds, threads, seed, stopped):
    # Send only the patterns used in this marker. IDs and set assignments
    # stay in Python; the subprocess returns poses in the same copy order.
    indices, shapes, fixed_angles, items, initial = {}, [], [], [], []
    for row, angle in zip(placements, angles, strict=True):
        key = row["size"], row["piece_id"]
        if key not in indices:
            indices[key] = len(shapes)
            idx = order.lookup[key]
            shapes.append(order.shapes[idx])
            fixed_angles.append(order.angles[idx] == 0)
        k = indices[key]
        items.append(k)
        xs, ys = zip(*row["vertices"])
        # Checker angles are absolute. A prescribed template is already rotated.
        initial.append((min(xs), min(ys), 0 if fixed_angles[k] else angle))

    end = time.monotonic() + seconds
    request = orjson.dumps(dict(width=order.width, length=length, seconds=seconds,
                                seed=seed, threads=min(2, threads), items=items,
                                shapes=[s.points for s in shapes], fixed_angles=fixed_angles, initial=initial))
    with subprocess.Popen([binary()], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=dict(os.environ, RAYON_NUM_THREADS="1")) as proc:
        try:
            proc.stdin.write(request)
            proc.stdin.close()
            pending = bytearray()
            while not stopped() and time.monotonic() < end + .1:
                if not select.select([proc.stdout], [], [], .05)[0]:
                    continue
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    if proc.wait(timeout=.2) != 0:
                        raise RuntimeError("Bộ xoay tự do đã dừng.")
                    break
                pending.extend(chunk)
                while b"\n" in pending and not stopped():
                    line, _, pending = pending.partition(b"\n")
                    poses = orjson.loads(line)
                    if len(poses) != len(items):
                        continue
                    yield [dict(row, vertices=shapes[idx].vertices(pose))
                           for row, idx, pose in zip(placements, items, poses)]
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
