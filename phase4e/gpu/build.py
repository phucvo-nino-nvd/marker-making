"""Private 4C PACK pair with a fail-closed placement gate + the stock CUDA decoder."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from phase4c.gpu import build as base

PLUGIN = "libpopulation_cuda.so"
PAIR = ("libcutting.so", "libpopulation.so")
POP = base.SRC / "population"
PLUGIN_SOURCES = ("grid.hpp", "kernel.cu", "fragment.cu")
PRIVATE_SOURCES = base.private_sources


def digest(data):
    return hashlib.sha256(data).hexdigest()


def private_sources(replay=False, population=True):
    """Only change the generated copy. Both .so files must see the same Tables."""
    if replay or not population:
        raise ValueError("4E requires the complete production-counter pair")
    files = PRIVATE_SOURCES(False, True)
    files["place.hpp"] = base.inject(
        files["place.hpp"], "bool gpu_failed=false;",
        "bool gpu_failed=false, granted4e=false;")
    files["kernel.cpp"] = base.inject(
        files["kernel.cpp"], "s.gpu_style14=true;", "s.gpu_style14=table.granted4e;")
    files["kernel.cpp"] += """
extern "C" void iu_4e_grant(void* ptr, int enabled) {
    auto& table=*static_cast<iu::Tables*>(ptr);
    table.granted4e=enabled!=0;
    // The driver context survives, but no device buffer or stream outlives
    // the grant. Before unlocking, release on the same calling thread.
    if (!enabled) table.gpu.reset();
}
"""
    return files


def plugin_command():
    return ["nvcc", "-std=c++17", "-O3", "-arch=sm_80", "-DNDEBUG", "--shared",
            "-Xcompiler=-fPIC", "-lineinfo", str(POP/"fragment.cu"), "-o", PLUGIN]


def plugin_sources():
    return {f: digest((POP/f).read_bytes()) for f in PLUGIN_SOURCES}


def validate(directory):
    directory = Path(directory)
    if directory.is_symlink() or any((directory/name).is_symlink() or
                                     not (directory/name).is_file()
                                     for name in (*PAIR, PLUGIN, "build.json")):
        raise ValueError(f"Missing private 4E build in {directory}")
    meta = json.loads((directory/"build.json").read_bytes())
    pair = meta["pair"]
    binaries = {name: digest((directory/name).read_bytes()) for name in (*PAIR, PLUGIN)}
    sources = {k: digest(v.encode()) for k, v in private_sources().items()}
    flags = {"-DIU_C_CPU", "-DIU_C_PACK", f"-DIU_GPU_MIN_ITEMS={meta['min_items']}"}
    cmds = (pair["cpu"], pair["cuda"], pair["population"]["command"])
    if (not 1 <= meta["min_items"] <= 1536 or pair["replay"]
            or pair["sources"] != sources
            or any(not flags <= set(cmd) or "-DIU_GPU_NO_PAIRS" in cmd for cmd in cmds)
            or "-arch=sm_80" not in pair["cuda"]
            or pair["population"]["smoke"] != dict(pop_profiles=4, gpu_stats=[0]*8)
            or meta["plugin_sources"] != plugin_sources()
            or meta["plugin_command"] != plugin_command()
            or meta["binaries"] != binaries or pair["sha256"] != binaries[PAIR[0]]
            or pair["population"]["sha256"] != binaries[PAIR[1]]):
        raise ValueError(f"Stale or mismatched 4E build in {directory}")
    return meta


def main():
    from contextlib import redirect_stdout
    from io import StringIO
    from unittest.mock import patch

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--min-items", type=int, default=96)
    args = parser.parse_args()
    if not 1 <= args.min_items <= 1536:
        parser.error("--min-items must be in 1..1536")
    out = args.directory.absolute()
    out.mkdir(parents=True, exist_ok=False)
    argv = ["phase4c.gpu.build", str(out/PAIR[0]), "--pack", "--population",
            "--min-items", str(args.min_items)]
    buffer = StringIO()
    with patch.object(base, "private_sources", private_sources), patch.object(sys, "argv", argv):
        with redirect_stdout(buffer):
            base.main()
    pair = json.loads(buffer.getvalue())
    base.linkage(out/PAIR[0], {"iu_4e_grant"})
    cmd = plugin_command()
    subprocess.run(cmd, check=True, cwd=out)
    linkage = base.linkage(out/PLUGIN, {"pop_cuda_create", "pop_cuda_destroy", "pop_cuda_batch",
                                        "pop_cuda_refresh", "pop_cuda_repair"})
    binaries = {name: digest((out/name).read_bytes()) for name in (*PAIR, PLUGIN)}
    meta = dict(pair=pair, min_items=args.min_items, plugin_sources=plugin_sources(),
                plugin_command=cmd, plugin_linkage=linkage, binaries=binaries)
    (out/"build.json").write_text(json.dumps(meta, indent=2)+"\n")
    validate(out)
    print(json.dumps(dict(directory=str(out), min_items=args.min_items, binaries=binaries)))


if __name__ == "__main__":
    main()
