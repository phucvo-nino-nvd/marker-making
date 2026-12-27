"""Launcher checks without needing a compiler, CUDA or a solver run."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from perf import pgo, speedup
from perf.gap import require_gap
from solve import v27_command


class Launcher(unittest.TestCase):
    def test_pair_isolation(self):
        with patch.dict(os.environ, {"IU_C_ROT_CACHE": "1", "IU_CUDA_LAUNCHER": "rust"}):
            for first, second, flag in (("cpu", "cpu-rot", "IU_C_ROT_CACHE"),
                                        ("hybrid", "hybrid-rust", "IU_CUDA_LAUNCHER")):
                a, b = [speedup.settings(speedup.MODES[name]) for name in (first, second)]
                self.assertEqual({k for k in a if a[k] != b[k]}, {flag})
                self.assertEqual(a[flag], "0" if first == "cpu" else "cpp")
                self.assertEqual(b[flag], "1" if first == "cpu" else "rust")

    def test_manifest_is_repeatable_and_excludes_profile_inputs(self):
        fit, available = pgo.split()
        choose = speedup.evaluation_files
        subset = choose(available, 100, 941)
        self.assertEqual(len(set(subset)), 100)
        self.assertFalse(set(fit) & set(subset))
        self.assertEqual(subset, choose(available[::-1], 100, 941))
        self.assertNotEqual(subset, choose(available, 100, 223))
        self.assertEqual(choose(available, 20, None), available[::len(available)//20][:20])
        with self.assertRaises(ValueError):
            choose(available, len(available)+1, None)

    def test_isolation_and_binary_selection(self):
        with patch.dict(os.environ, {"IU_CUDA": "1", "IU_CUDA_CACHE": "1", "IU_C_RUST": "1",
                                    "IU_FAST_CHECK": "1", "CARGO_BUILD_TARGET": "stale",
                                    "IU_NEST_BIN": "/wrong", "IU_TRAIN_BIN": "/stale",
                                    "RUSTFLAGS": "-Ctarget-cpu=native"}):
            env = speedup.settings(speedup.MODES["baseline"])
            self.assertTrue(all(env[k] == "0" for k in
                                ("IU_CUDA", "IU_CUDA_CACHE", "IU_C_RUST", "IU_FAST_CHECK")))
            for name in ("RUSTFLAGS", "CARGO_BUILD_TARGET", "IU_NEST_BIN", "IU_TRAIN_BIN"):
                self.assertNotIn(name, env)
            self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "")
            os.environ["IU_TRAIN_BIN"] = "relative/nest"
            with self.assertRaises(ValueError):
                v27_command()
            os.environ["IU_TRAIN_BIN"] = sys.executable
            with (patch("solve.subprocess.run", side_effect=AssertionError("unexpected rebuild")),
                  patch("solve.require_gap") as gap):
                self.assertEqual(v27_command()[0], sys.executable)
                gap.assert_called_once_with(Path(sys.executable), 1)

    def test_sheet_build_ignores_order_override(self):
        target = pgo.SOLVER / "target-train"
        binary = target / "release" / "nest"
        with (patch.dict(os.environ, IU_NEST_BIN=sys.executable, IU_TRAIN_BIN=""),
              patch("solve.shutil.which", return_value=sys.executable),
              patch("solve.subprocess.run") as build,
              patch("solve.require_gap") as gap):
            self.assertEqual(v27_command()[0], str(binary))
            command = build.call_args.args[0]
            self.assertEqual(command[command.index("--features") + 1], "train-gap-1mm")
            self.assertEqual(command[command.index("--target-dir") + 1], target)
            self.assertEqual(command[command.index("--bin") + 1], "nest")
            gap.assert_called_once_with(binary, 1)

    def test_reject_swapped_binaries(self):
        for expected in (0, 1):
            with (self.subTest(expected=expected),
                  patch("perf.gap.subprocess.check_output", return_value=f"{1 - expected}\n"),
                  self.assertRaisesRegex(ValueError, f"Expected gap {expected} mm")):
                require_gap(Path("nest"), expected)

    def test_separate_pgo_cases(self):
        fit, evaluation = pgo.split()
        self.assertEqual(len(fit), pgo.FIT_COUNT)
        self.assertFalse(set(fit) & set(evaluation))
        self.assertEqual(fit, pgo.split()[0])
        self.assertTrue(all(p.parent == pgo.TRAIN for p in fit + evaluation))

    def test_stale_profile_rejected(self):
        with TemporaryDirectory() as tmp, patch.object(pgo, "recipe", return_value={"v": 1}):
            folder = Path(tmp)
            data = folder / "merged.profdata"
            data.write_bytes(b"counters")
            (folder / "training.json").write_text(json.dumps(
                dict(recipe={"v": 1}, sha256=pgo.digest(data))))
            self.assertEqual(pgo.profile(folder, False), data)
            data.write_bytes(b"other")
            with self.assertRaises(ValueError):
                pgo.profile(folder, False)

    def test_cached_and_fresh_profiles(self):
        for label in ("all", "pgo"):
            mode = speedup.MODES[label]
            env = {"IU_PERF_DIR": str(pgo.ROOT / "runs")}
            train = mode.cuda
            folder = pgo.ROOT / "runs" / ("train-gap1" if train else "orders-gap0") / label
            with (patch.object(pgo, "fit", return_value=Path(__file__)) as fit,
                  patch.object(pgo, "profile", return_value=Path(__file__)) as reuse,
                  patch.object(pgo, "build", return_value=Path("nest")) as build):
                self.assertEqual(speedup.artifact(mode, env, fit=True, train=train),
                                 speedup.artifact(mode, env, train=train))
                fit.assert_called_once_with(folder, env, mode.cuda, train)
                reuse.assert_called_once_with(folder, mode.cuda, train)
                self.assertEqual(build.call_count, 2)
                self.assertEqual(build.call_args.kwargs["use"], Path(__file__))

    def test_gpu_flags_and_observed_calls(self):
        for name, cache in (("gpu-base", "0"), ("gpu-avx", "0"), ("hybrid", "1"), ("all", "1")):
            env = speedup.settings(speedup.MODES[name])
            self.assertEqual((env["IU_CUDA"], env["IU_CUDA_CACHE"]), ("1", cache))
        with self.assertRaises(ValueError):
            speedup.check_gpu({"IU_CUDA_UUID": "0", "CUDA_VISIBLE_DEVICES": "0"})
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "a.json.log").write_text("[SLOT] code=0 at=0\n[CUDA] n=4\n")
            (folder / "b.json.log").write_text("[SLOT] code=-3 at=40\n[CUDA] CPU fallback rc=-1\n")
            (folder / "c.json.log").write_text("")
            self.assertEqual(speedup.gpu_activity(folder),
                             dict(logs=3, cases_with_success=1, slot_calls=1,
                                  compression_calls=1, reported_errors=2))

    def test_train_passes_only_sheet_binary(self):
        with TemporaryDirectory() as tmp:
            output = Path(tmp) / "train"
            args = ["speedup", "train", "cpu", "--threads", "1", "--output", str(output)]
            binary = Path(sys.executable)
            with (patch.object(sys, "argv", args),
                  patch.dict(os.environ, IU_NEST_BIN="/stale", IU_TRAIN_BIN="/stale"),
                  patch.object(speedup, "artifact", return_value=(binary, None)),
                  patch.object(speedup, "require_gap") as gap,
                  patch.object(speedup, "run_train") as run):
                speedup.main()
            gap.assert_called_once_with(binary, 1)
            env = run.call_args.args[1]
            self.assertEqual(env["IU_TRAIN_BIN"], str(binary))
            self.assertNotIn("IU_NEST_BIN", env)

    def test_orders_pass_selected_binary_and_flags(self):
        with TemporaryDirectory() as tmp:
            for label in ("baseline", "avx", "cpu", "cpu-rot", "pgo"):
                output = Path(tmp) / label
                args = ["speedup", "orders", label, "--output", str(output)]
                binary = Path(sys.executable)
                with (patch.object(sys, "argv", args),
                      patch.object(speedup, "artifact", return_value=(binary, None)),
                      patch.object(speedup, "require_gap") as gap,
                      patch.object(speedup.subprocess, "run", side_effect=lambda *a, **kw: output.mkdir()) as run):
                    speedup.main()
                gap.assert_called_once_with(binary, 0)
                self.assertIn(str(pgo.ROOT / "bench.py"), run.call_args.args[0])
                env = run.call_args.kwargs["env"]
                self.assertEqual(env["IU_NEST_BIN"], str(binary))
                self.assertNotIn("IU_TRAIN_BIN", env)
                self.assertEqual(env["IU_C_RUST"], str(int(label != "baseline")))
                self.assertEqual(env["IU_FAST_CHECK"], str(int(label in ("cpu", "cpu-rot", "pgo"))))
                self.assertEqual(env["IU_C_ROT_CACHE"], str(int(label == "cpu-rot")))
                self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "")
                self.assertTrue(json.loads((output / "speedup.json").read_text())["completed"])


if __name__ == "__main__":
    unittest.main()
