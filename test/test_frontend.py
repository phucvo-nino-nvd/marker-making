import json
from unittest.mock import patch

import numpy as np

from frontend import server
from solver.sheet import check

inp = json.loads((server.ROOT / "data/train/set_000005.json").read_text())
pieces = {p["id"]: np.array(p["vertices"]) for p in inp["pieces"] if "vertices" in p}

try:
    server.enqueue({"sample": inp}, 3, 1, "other")
except ValueError:
    pass
else:
    raise AssertionError("invalid rotation")

with patch("subprocess.Popen"), patch.object(server, "require_gap") as gap:
    server.enqueue({"sample": inp}, 3, 1, "free")
    server.launch(server.jobs["sample"])
    gap.assert_called_with(server.NEST, 1)
    assert "device" not in server.jobs["sample"]
    server.jobs.pop("sample")

# The fixed-sheet checker permits any rotation. Check grain direction separately.
for mode in ("fixed", "set"):
    server.enqueue({"sample": inp}, 3, 1, mode)
    job = server.jobs["sample"]
    server.launch(job)
    assert job["proc"].wait(timeout=10) == 0
    result = json.loads(server.output(job).read_text())
    score = check(inp, result)
    assert score["valid"] and score["n"] == result["meta"]["n"] > 0
    directions = {}
    for p in result["placements"]:
        if "vertices" not in p:
            continue
        src, dst = pieces[p["piece_id"]], np.array(p["vertices"])
        sign = 1 if np.allclose(dst - dst[0], src - src[0], atol=1e-6, rtol=0) else -1
        assert sign == 1 or mode == "set"
        assert directions.setdefault(p["set_id"], sign) == sign
        np.testing.assert_allclose(dst - dst[0], sign * (src - src[0]), atol=1e-6, rtol=0)
print("ok")
