import json
import os
from unittest.mock import patch

import numpy as np

from frontend import server
from solver._sheet import check

inp = json.loads((server.ROOT / "data/train/set_000005.json").read_text())
pieces = {p["id"]: np.array(p["vertices"]) for p in inp["pieces"] if "vertices" in p}

with patch.object(server, "GPU_AVAILABLE", False):
    for device, rotation in (("gpu", "free"), ("cpu", "other"), ("other", "fixed")):
        try:
            server.enqueue({"sample": inp}, 3, 1, device, rotation)
        except ValueError:
            continue
        raise AssertionError((device, rotation))

with patch.object(server, "GPU_AVAILABLE", True), patch.dict(os.environ, CUDA_VISIBLE_DEVICES="GPU-test", IU_CUDA_UUID="GPU-test"):
    with patch("subprocess.Popen") as spawn, patch.object(server, "require_gap") as gap:
        for device in ("cpu", "gpu"):
            server.enqueue({device: inp}, 3, 1, device, "free")
            server.launch(server.jobs[device])
            gap.assert_called_with(server.NEST, 1)
            env = spawn.call_args.kwargs["env"]
            assert env["CUDA_VISIBLE_DEVICES"] == ("" if device == "cpu" else "GPU-test")
            assert ("IU_CUDA_UUID" in env) == (device == "gpu")

# The fixed-sheet checker permits any rotation. Check grain direction separately.
for mode in ("fixed", "set"):
    server.enqueue({"sample": inp}, 3, 1, "cpu", mode)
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
