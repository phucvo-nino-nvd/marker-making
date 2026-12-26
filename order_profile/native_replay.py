"""Shared source and checkpoint loaders from the 6da3181 CPU profiling run."""
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "solver/cutting/native"
FLAGS = "-std=c++17 -O3 -DNDEBUG -Wall -Wextra -fPIC -shared -pthread".split()
STYLES = (12, 14)
LEVELS = 40
TIMEOUT = 120.


def sources():
    files = [SRC / "kernel.cpp", *sorted(SRC.glob("*.hpp"))]
    return {path.name: path.read_text(encoding="utf-8") for path in files}


def marker(folder, checkpoint):
    from solver.cutting.checker import Checker
    from solver.cutting.model import Order, by_size

    data = (ROOT / "data/orders" / f"{folder.name}.json").read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    trace = folder / "trace.json"
    if trace.exists() and json.loads(trace.read_bytes())["input_sha256"] != digest:
        raise ValueError("Order hash differs from trace")
    inp = json.loads(data)
    order, checker = Order(inp, "free", {}), Checker(inp, cache=False)
    saved = (folder / f"{checkpoint}.json").read_bytes()
    result = json.loads(saved)["candidates"][0]["result"]
    score = checker.check(result, rotation="free")
    if not score["valid"]:
        raise ValueError(score["errors"])
    m = max(score["markers"], key=lambda x: x["length_mm"] * x["layers"])
    mix, items, initial = order.edit(result, m["marker_id"], [])
    meta = dict(marker_id=m["marker_id"], mix=by_size(mix), layers=m["layers"],
                start_mm=m["length_mm"], n_items=len(items), input_sha256=digest,
                checkpoint_sha256=hashlib.sha256(saved).hexdigest())
    return meta, order, checker, mix, items, initial
