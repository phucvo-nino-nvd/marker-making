import json
import os
import sys
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bench import evaluate, run
from solver.sheet import set_area
from solver.solve import solve, v27_command

inp = {"L": 60, "W": 30, "pieces": [
    {"id": "R", "quantity": 1, "vertices": [[0, 0], [40, 0], [40, 25], [0, 25]]}]}

for options in ({"budget": 0}, {"budget": float("nan")}, {"budget": float("inf")},
                {"threads": 0}, {"seed": -1}, {"seed": 1 << 64}):
    try:
        v27_command(**options)
    except ValueError:
        continue
    raise AssertionError(options)

with TemporaryDirectory() as tmp:
    source = Path(tmp, "input.json")
    source.write_text(json.dumps(inp))
    out = Path(tmp, "out")
    out.mkdir()
    solution = out / source.name
    for bad in ("{}", "{", "null", '{"placements": false}'):
        solution.write_text(bad)
        assert evaluate(inp, solution)[0] == "INVALID"
    solution.write_text('{"placements": [], "meta": {"n": 999}}')
    assert evaluate(inp, solution)[2]["n"] == 0

    assert solve(inp, solution, budget=3, seed=0) == 1
    data = json.loads(solution.read_text())
    assert data["meta"]["solver"] == "nest-sparrow" and data["meta"]["seed"] == 0
    with patch("solver.solve.tempfile.TemporaryDirectory", side_effect=AssertionError):
        assert solve(source, solution, budget=3, seed=0) == 1
    assert json.loads(solution.read_text())["placements"] == data["placements"]
    with patch("solver.sheet.set_area", side_effect=AssertionError):
        assert evaluate(inp, solution, a_set=set_area(inp))[0] == "SUCCESS"
    try:
        solve(source, source)
    except ValueError:
        assert json.loads(source.read_text()) == inp
    else:
        raise AssertionError("accepted input as output")

    # A valid checkpoint must not hide a subsequent crash.
    slots = Queue()
    slots.put(str(min(os.sched_getaffinity(0))))
    row, wa = run(source, out, slots, command=[sys.executable, "-c", "raise SystemExit(7)"])
    assert row["status"] == "CRASH" and row["exit_code"] == 7 and wa == 60 * 30
    with patch("bench.TIME_LIMIT", 0.1):
        row, wa = run(source, out, slots, command=[sys.executable, "-c", "import time; time.sleep(5)"])
    assert row["status"] == "TIMEOUT" and not row["valid"] and wa == 60 * 30
print("ok")
