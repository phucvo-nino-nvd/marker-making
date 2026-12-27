"""Improve one marker at any angle, starting from a checked layout."""
from __future__ import annotations

import os
import select
import subprocess
import time
from pathlib import Path

import orjson

BINARY = Path(__file__).resolve().parents[1] / "target" / "release" / "turn"


def available():
    return os.access(BINARY, os.X_OK)


def improve(order, rows, angles, length, seconds, seed, stop):
    """Yield shorter outlines in the order of rows. The caller checks each one."""
    indices, shapes, items, initial = {}, [], [], []
    for row, angle in zip(rows, angles, strict=True):
        key = row["size"], row["piece_id"]
        if key not in indices:
            indices[key] = len(shapes)
            shapes.append(order.source[order.lookup[key]])
        items.append(indices[key])
        xs, ys = zip(*row["vertices"])
        initial.append((min(xs), min(ys), angle))

    end = time.monotonic() + seconds
    request = orjson.dumps(dict(width=order.width, length=length, seconds=seconds, seed=seed, threads=2,
                                items=items, shapes=[p.points for p in shapes], initial=initial))
    with subprocess.Popen([BINARY], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=dict(os.environ, CUDA_VISIBLE_DEVICES="", RAYON_NUM_THREADS="1")) as proc:
        try:
            proc.stdin.write(request)
            proc.stdin.close()
            pending = bytearray()
            while not stop() and time.monotonic() < end + .1:
                if not select.select([proc.stdout], [], [], .05)[0]:
                    continue
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                pending.extend(chunk)
                while b"\n" in pending and not stop():
                    line, _, pending = pending.partition(b"\n")
                    poses = orjson.loads(line)
                    if len(poses) == len(items):
                        yield [shapes[k].turned(a).vertices((x, y, 0)) for k, (x, y, a) in zip(items, poses)]
        finally:
            if proc.poll() is None:
                proc.kill()
