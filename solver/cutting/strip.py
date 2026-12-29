"""Optional translation-only LP on the original polygon edges, one CPU."""
from __future__ import annotations
import math
import os
import subprocess
import orjson
from pathlib import Path

BINARY = Path(__file__).resolve().parents[1] / "target" / "release" / "strip"
B911_COMMAND = (BINARY, "--b911")


def available():
    return os.access(BINARY,os.X_OK)


def compact(order,items,poses,seed,seconds,*,path=None):
    """The caller independently validates the winning candidate."""
    if seconds < .025 or not poses or any(it.lock is not None for it in items):
        return None
    path=path or BINARY
    if not os.access(path,os.X_OK):
        return None
    payload=dict(W=order.width,shapes=[p.points for p in order.shapes],seconds=seconds,
                 threads=1,seed=seed,initial=poses,
                 items=[(it.shape,pose[2] if order.rotation=="set" else it.angle)
                        for it,pose in zip(items,poses)])
    before=max(x+order.shapes[it.shape].width for it,(x,y,a) in zip(items,poses))
    try:
        run=subprocess.run([path,"--polish"],input=orjson.dumps(payload)+b"\n",
            env=dict(os.environ,RAYON_NUM_THREADS="1"),
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=seconds+.25)
        rows=run.stdout.splitlines()
    except subprocess.TimeoutExpired as exc:
        rows=(exc.stdout or b"").splitlines()
    except OSError:
        return None
    for line in reversed(rows):
        try:
            row=orjson.loads(line)
            out=[(x,y,a) for x,y,a in row["poses"]]
            if (len(out)==len(items) and all(math.isfinite(x) and math.isfinite(y)
                and a in (0,180) for x,y,a in out) and
                max(x+order.shapes[it.shape].width for it,(x,y,a) in zip(items,out))<before-1e-6):
                return out
        except (ValueError,TypeError,KeyError,ArithmeticError):
            continue
    return None
