"""Lease, fallback and evidence tests. No GPU, nvcc or solver run required."""
from copy import deepcopy
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from . import build, gate
from .audit import FIELDS, check_windows, summarize, verify

UUID = "GPU-12345678-1234-1234-1234-123456789abc"
OTHER = UUID.replace("12345678-", "bbbbbbbb-", 1)
INFO = dict(uuid=UUID, index=0, name="NVIDIA A100-SXM4-80GB", capability="8.0",
            util_pct=0., free_mib=80000, used_mib=2000)


class GateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for context in (patch.dict(os.environ, IU_CUDA_UUID=UUID, IU_CUDA_GATES=tmp.name,
                                   CUDA_VISIBLE_DEVICES=UUID, IU_CUDA="1"),
                        patch.object(gate.device, "verify", return_value=INFO),
                        patch.object(gate, "runtime_uuid", return_value=UUID)):
            context.start()
            self.addCleanup(context.stop)

    def test_unassigned_stays_cpu(self):
        os.environ["CUDA_VISIBLE_DEVICES"] = "0"
        with gate.Gate().claim("population") as granted:
            self.assertFalse(granted)
        gate.runtime_uuid.assert_not_called()

    def test_runtime_identity_required(self):
        gate.runtime_uuid.return_value = OTHER
        g = gate.Gate()
        with g.claim("placement") as granted:
            self.assertFalse(granted)
        self.assertTrue(g.report()["disabled"])
        self.assertEqual(g.report()["windows"], [])

    def test_usage_guard(self):
        gate.device.verify.return_value = dict(INFO, util_pct=80.)
        with gate.Gate().claim("placement") as granted:
            self.assertFalse(granted)
        gate.runtime_uuid.assert_not_called()

    def test_same_process_combination_and_release(self):
        g = gate.Gate()
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            with g.claim("placement") as first:
                self.assertTrue(first)
                with g.claim("population") as second:
                    self.assertTrue(second)
                    with g.borrow(max_util=20) as state:
                        self.assertEqual(state["uuid"], UUID)
                with g.claim("population") as repeated:
                    self.assertFalse(repeated)
                raise RuntimeError("interrupted")
        self.assertEqual(g.report()["acquired"], 1)
        self.assertEqual(g.report()["shared"], 1)
        with self.assertRaises(gate.device.DeviceUnavailable):
            with g.borrow(max_util=20):
                self.fail("lease retained after exception")
        with gate.Gate().claim("population") as granted:
            self.assertTrue(granted)

    def test_real_process_flock(self):
        # Patch device discovery in the child, keep the actual Linux flock.
        code = """
from phase4e.gpu import gate
gate.runtime_uuid=lambda: %r
gate.device.verify=lambda *a, **kw: %r
with gate.Gate().claim('population') as ok:
    print(int(ok))
""" % (UUID, INFO)
        def child():
            return subprocess.check_output([sys.executable, "-B", "-c", code],
                                           text=True, timeout=10).strip()
        with gate.Gate().claim("placement") as granted:
            self.assertTrue(granted)
            self.assertEqual(child(), "0")
        self.assertEqual(child(), "1")


def trace(mode="both", decoded=True, placed=True):
    lease = dict(acquired=int(decoded or placed), busy=0, shared=int(decoded and placed),
                 skipped=0, population=int(decoded), placement=int(placed),
                 tries_population=int(mode != "placement"), tries_placement=int(mode != "population"),
                 pid=1234, windows=[[100,200]] if decoded or placed else [],
                 identity=INFO if decoded or placed else None, disabled=False, probe_s=.01)
    lease["busy"] = lease["tries_population"]+lease["tries_placement"]-int(decoded)-int(placed)
    stats = dict(population_cpu_layouts=9)
    if decoded:
        stats.update(population_acquired=1, population_released=1, gpu_layouts=48,
                     population_cuda_layouts=48, population_cuda_launches=1,
                     population_cuda_batch_s=.013)
    placement = dict.fromkeys(FIELDS, 0)
    if placed:
        placement.update(attempts=6, success=5, fallback=1, gpu_us=12, h2d_bytes=28, d2h_bytes=21)
    return dict(device="cpu" if mode == "placement" else "gpu", stats=stats,
                gpu4e=summarize(mode, UUID, stats, placement, lease, 48,
                                "adaptive" if mode != "placement" else None))


class AuditTests(unittest.TestCase):
    def test_independent_and_combined(self):
        for mode in ("population", "placement", "both"):
            d = verify(trace(mode, mode != "placement", mode != "population"), mode, UUID)
            self.assertTrue(d["requested_ok"])

    def test_no_activity_cannot_count_as_gpu(self):
        for decoded, placed in ((True, False), (False, True), (False, False)):
            tr = trace("both", decoded, placed)
            with self.assertRaises(ValueError):
                verify(tr, "both", UUID)
            self.assertFalse(verify(tr, "both", UUID, require_dispatch=False)["requested_ok"])
            tr["gpu4e"]["requested_ok"] = True
            with self.assertRaises(ValueError):
                verify(tr, "both", UUID, require_dispatch=False)

    def test_invalid_evidence(self):
        for section, field in (("placement", "gpu_us"), ("placement", "h2d_bytes"),
                               ("population", "launches"), ("population", "layouts"),
                               ("lease", "acquired")):
            tr = trace()
            tr["gpu4e"][section][field] = 0
            with self.assertRaises(ValueError):
                verify(tr, "both", UUID)
        tr = trace()
        tr["gpu4e"]["placement"]["errors"] = 1
        with self.assertRaises(ValueError):
            verify(tr, "both", UUID, require_dispatch=False)

    def test_overlap_by_uuid(self):
        a = trace()["gpu4e"]
        b = deepcopy(a)
        b["lease"]["windows"] = [[199, 300]]
        with self.assertRaises(ValueError):
            check_windows([a, b])
        b["uuid"] = OTHER
        check_windows([a, b])
        b["uuid"] = UUID
        b["lease"]["windows"] = [[200, 300]]
        check_windows([a, b])

    def test_private_pair_fail_closed(self):
        source = build.private_sources()
        self.assertIn("granted4e=false", source["place.hpp"])
        self.assertIn("s.gpu_style14=table.granted4e;", source["kernel.cpp"])
        self.assertNotIn("s.gpu_style14=true;", source["kernel.cpp"])
        self.assertIn("table.gpu.reset();", source["kernel.cpp"])
        self.assertIn("population/grid.hpp", source)


if __name__ == "__main__":
    unittest.main()
