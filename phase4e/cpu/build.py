"""Private GCC/Clang builds. Never link these to the population kernel."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha1, sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic

from order_profile.native_replay import FLAGS, SRC
from .probe import generate

# git ls-tree f1def0a:solver/cutting/native, excluding Python, build.sh and population.
REF = {
    "alns.hpp": "954043caa75ffde9a4830fb70ff2125d2208eaec",
    "assign.hpp": "0c04135ec929570d0c10665507de11e524f39b9c",
    "compact4.hpp": "ec72f3428d6ef1dea7f2bec5c054cd1116fb4ddd",
    "escape4d.hpp": "6ca16bd7a022fe5aa0c6000f55d6968524a634d9",
    "guided.hpp": "0c03edf481c408b9af26450862a49e52ce80c2b2",
    "improve.hpp": "90ae12d076d6d7ecb5c9cd60adc2e36215e354f2",
    "kernel.cpp": "fc692572367ef0f54a2f806870e6cd7ff89231bd",
    "place.hpp": "b2be19c8b275369c65586039016d0b717bf5ef99",
    "profile.hpp": "efd954eec2a760ffa5e3ab1326574e4bfea1b2bf",
    "relax.hpp": "2fb193c0c5f37ffdd4fb4f905f03a4889a1ec2f1",
    "rows.hpp": "01f5a0b4e3ec346dd90df8eda0696d8e967db30d",
}
STRESS, RING, LOAD = "-DIU_E_STRESS", "-DIU_E_RING", "-DIU_E_LOAD_AVX2"
AVX = ["-mavx2", "-ffp-contract=off"]
ARMS = {"ref": [], "base": [], "profile": [], "stress": [STRESS], "ring": [RING],
        "avx2": AVX, "load": [*AVX, LOAD], "all": [*AVX, STRESS, LOAD, RING],
        "clang": ["-ffp-contract=off"], "native": ["-march=native", "-ffp-contract=off"],
        "lto": ["-flto"], "pgo": []}


def check_reference(path):
    def blob(p):
        data = p.read_bytes().replace(b"\r\n", b"\n")
        return sha1(f"blob {len(data)}\0".encode()+data).hexdigest()
    hashes = {p.name: blob(p) for p in [path/"kernel.cpp", *path.glob("*.hpp")]}
    if hashes != REF:
        raise ValueError("Expected native sources at f1def0a: " +
                         ", ".join(k for k in hashes.keys() | REF.keys() if hashes.get(k) != REF.get(k)))


def build(opt):
    check_reference(opt.reference)
    host_avx = "avx2" in Path("/proc/cpuinfo").read_text().split()

    def compile_arm(arm):
        compiler = (os.environ.get("CLANGXX", "clang++") if arm == "clang"
                    else os.environ.get("GXX", "g++"))
        if not shutil.which(compiler):
            if arm == "clang":
                return arm, dict(skipped=f"Missing {compiler}")
            raise FileNotFoundError(compiler)
        if "-mavx2" in ARMS[arm] and not host_avx:
            return arm, dict(skipped="Host lacks AVX2")
        folder = opt.out/arm
        folder.mkdir()
        original = generate(opt.reference if arm == "ref" else SRC, folder, arm == "profile")
        hashes = {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}
        version = subprocess.check_output([compiler, "--version"], text=True).splitlines()[0]
        commands = []
        lib = folder/"libcutting.so"

        def invoke(*extra):
            cmd = [compiler, *FLAGS, "-DIU_C_CPU", *ARMS[arm], *extra,
                   "kernel.cpp", "-o", lib.name]
            commands.append(cmd)
            with (folder/"build.log").open("a") as f:
                subprocess.run(cmd, cwd=folder, check=True, stdout=f, stderr=subprocess.STDOUT)

        start = monotonic()
        training = None
        if arm == "pgo":
            # Same output name, same working directory. Never load the
            # training DSO in the benchmark process, even transiently.
            data = folder/"counters"
            data.mkdir()
            invoke("-fprofile-generate="+str(data))
            cmd = [sys.executable, "-m", "phase4e.cpu.replay", str(opt.root),
                   "--train", str(lib), "--levels", str(min(opt.levels, 24)),
                   "--escape", opt.escape]
            subprocess.run(cmd, check=True)
            training = dict(cmd=cmd, seed=941, gcda=sum(1 for _ in data.rglob("*.gcda")))
            if not training["gcda"]:
                raise RuntimeError("No GCC training counts")
            invoke("-fprofile-use="+str(data), "-Werror=missing-profile")
        else:
            invoke()
        print("built", arm, flush=True)
        return arm, dict(compiler=version, commands=commands, seconds=monotonic()-start,
                         training=training, source_sha256=original, private_sha256=hashes,
                         binary_sha256=sha256(lib.read_bytes()).hexdigest())

    with ThreadPoolExecutor(max_workers=opt.jobs) as pool:
        return dict(pool.map(compile_arm, opt.arms))
