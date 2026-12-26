"""Build libcutting and libpopulation together. They share C++ objects by pointer."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess

from order_profile.native_replay import FLAGS, SRC

MODES = {
    "stock": [],
    "cpu": ["-DIU_C_CPU"],
    "next": ["-DIU_C_CPU", "-DIU_C_PACK"],
    "isa": ["-DIU_C_CPU", "-DIU_C_PACK"],
}
DEFAULT_MODES = ("stock", "cpu", "next")
SOURCES = {"libcutting.so":"kernel.cpp", "libpopulation.so":"population/repair.cpp"}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def headers():
    paths = [SRC/"kernel.cpp", *sorted(SRC.glob("*.hpp")), *sorted((SRC/"population").glob("*.hpp")),
             *sorted((SRC/"population").glob("*.cpp"))]
    return {str(p.relative_to(SRC)):sha(p) for p in paths}


def compile_args(tag, name):
    if name == "libpopulation.so":
        extra = ["-march=native"]
    elif tag == "isa":
        extra = ["-march=native", "-ffp-contract=off"]
    else:
        extra = []
    return [*FLAGS, *extra, *MODES[tag], SOURCES[name], "-o"]


def validate(directory):
    tag = directory.name
    if tag not in MODES or not directory.is_dir() or directory.is_symlink():
        raise ValueError(f"Missing or invalid native pair directory: {directory}")
    for filename in ("pair.json", *SOURCES):
        path = directory/filename
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Missing or invalid native pair file: {path}")
    meta = json.loads((directory/"pair.json").read_bytes())
    if meta["mode"] != tag or meta["defines"] != MODES[tag] or meta["source"] != headers():
        raise ValueError(f"Stale native pair in {directory}")
    if set(meta["commands"]) != set(SOURCES) or set(meta["binaries"]) != set(SOURCES):
        raise ValueError(f"Unexpected library list in {directory}")
    if len({cmd[0] for cmd in meta["commands"].values()}) != 1:
        raise ValueError(f"Different compilers in {directory}")
    for lib in SOURCES:
        # The complete pair may be copied to another machine or checkout.
        cmd = meta["commands"][lib]
        if cmd[1:-1] != compile_args(tag, lib) or Path(cmd[-1]).parts[-2:] != (tag, lib):
            raise ValueError(f"Unexpected build flags or output for {directory/lib}")
        if sha(directory/lib) != meta["binaries"][lib]:
            raise ValueError(f"{lib} does not belong to {directory}")
    return meta


def build(folder, tag, compiler):
    dest = folder/tag
    source = headers()
    dest.mkdir(parents=True, exist_ok=False)
    commands = {name: [compiler, *compile_args(tag, name), str((dest/name).resolve())]
                for name in SOURCES}
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda cmd:subprocess.run(cmd,cwd=SRC,check=True), commands.values()))
    meta = dict(mode=tag, defines=MODES[tag], source=source, commands=commands,
                compiler=subprocess.check_output([compiler,"--version"],text=True).splitlines()[0],
                binaries={name:sha(dest/name) for name in SOURCES})
    (dest/"pair.json").write_text(json.dumps(meta,indent=2)+"\n")
    validate(dest)
    print(tag, meta["binaries"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modes", nargs="+", choices=list(MODES), default=DEFAULT_MODES)
    parser.add_argument("--out", type=Path, default=Path("pairs4c"))
    args = parser.parse_args()
    if len(set(args.modes)) != len(args.modes):
        parser.error("Each native pair must be built only once")
    with ThreadPoolExecutor(len(args.modes)) as pool:
        list(pool.map(lambda m:build(args.out, m, os.environ.get("CXX", "c++")), args.modes))


if __name__ == "__main__":
    main()
