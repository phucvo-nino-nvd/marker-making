"""Audited 4E waves. Invoke as a module from the repository root on Linux."""
import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

from phase4a.audit import inspect
from phase4c import campaign as c, study
from phase4d.campaign import inputs as baseline_inputs
from phase4e.build import MODES
from phase4e.gpu import audit, build
from solver.cutting.device import UUID

GPU = {"pop": "population", "place": "placement", "both": "both"}
GPU_DIR = Path("pairs4e/cuda")
ARCHIVES = {"arch1", "arch3", "arch5", "arch8"}
TRAINED = {"pgo", "epgo"}
LAUNCH, TRIAL, PAIRS, AUDIT = c.launch, c.trial.launch, c.checked_pairs, c.audit


def config(tag):
    names = [] if tag == "finish" else tag.split("+")
    options = set(names)
    kernel = options & (set(MODES) | {"pack", *TRAINED, *GPU})
    pivot = options & {"escape", "gate", "large"}
    archive = options & ARCHIVES
    if (len(names) != len(options) or any(len(s) > 1 for s in (kernel, pivot, archive))
            or options - kernel - pivot - archive - {"adapt"}):
        raise ValueError(f"Unknown or conflicting arm: {tag}")
    selected = next(iter(kernel), "cpu")
    lib = selected if selected in MODES or selected in TRAINED else "next" if kernel else "cpu"
    flags = dict(IU_D_ESCAPE=str(int(bool(pivot))), IU_D_LAYOUT="0", IU_D_REGION="0")
    if pivot and "escape" not in pivot:
        flags["IU_E_ESCAPE"] = next(iter(pivot))
    if archive:
        flags["IU_E_ARCHIVE"] = next(iter(archive))[4:]
    if "adapt" in options:
        flags["IU_E_ADAPT"] = "1"
    return dict(lib=f"pairs4c/{lib}", rust=True, flags=flags, gpu=GPU.get(selected))


def inputs():
    hashes = baseline_inputs()
    for pattern in ("phase4e/*.py", "phase4e/gpu/*.py", "phase4c/gpu/*.py"):
        for path in sorted(Path().glob(pattern)):
            hashes[str(path)] = c.sha(path)
    return hashes


def identity(uuid):
    return hashlib.sha256(uuid.encode()).hexdigest()


def checked_pairs(settings):
    classic = {tag:cfg for tag,cfg in settings.items() if Path(cfg["lib"]).name not in TRAINED}
    with patch.dict(c.MODES, MODES):
        hashes = PAIRS(classic)
    for pgo_dir in sorted({Path(cfg["lib"]) for k,cfg in settings.items() if k not in classic}):
        if pgo_dir.name == "epgo":
            from phase4e.energy.pair import validate
            for path in sorted(Path("phase4e/energy").glob("*")):
                if path.suffix in {".py", ".hpp"}:
                    hashes[str(path)] = c.sha(path)
        else:
            from phase4e.pgo import validate
        hashes.update(PAIRS({"cpu": {"lib": "pairs4c/cpu"}}))
        pair = validate(pgo_dir)
        hashes[str(pgo_dir/"pair.json")] = c.sha(pgo_dir/"pair.json")
        hashes.update({str(pgo_dir/k): v for k, v in pair["binaries"].items()})
        hashes.update({str(c.NATIVE_SOURCE/k): v for k, v in pair["source"].items()})
    if any(s["gpu"] for s in settings.values()):
        meta = build.validate(GPU_DIR)
        hashes[str(GPU_DIR/"build.json")] = c.sha(GPU_DIR/"build.json")
        hashes.update({str(GPU_DIR/k): v for k, v in meta["binaries"].items()})
    return hashes


def devices():
    ids = os.environ.get("PHASE4E_DEVICES", "").split(",")
    if len(set(ids)) != 2 or len(ids) != 2 or not all(UUID.fullmatch(i) for i in ids):
        raise ValueError("Use PHASE4E_DEVICES=GPU-...,GPU-... for two distinct UUIDs")
    return ids


def launch(args, wave, tag):
    cfg = config(tag)
    mode = cfg["gpu"]
    ids = devices() if mode else []
    original = c.child_env

    def environment(variant, target, libdir):
        env = original(variant, target, libdir)
        for var in list(env):
            if var.startswith(("IU_D_", "IU_E_", "PHASE4E_", "IU_CUDA")):
                del env[var]
        env.update(cfg["flags"])
        if mode:
            uuid = ids[(args.orders.index(target.name) + args.seed) % 2]
            env.update(IU_CUDA="1", IU_CUDA_UUID=uuid, CUDA_VISIBLE_DEVICES=uuid,
                       IU_CUDA_GATES=str(Path("pairs4e/locks").resolve()),
                       IU_CUDA_BATCH="adaptive", PHASE4E_GPU=mode,
                       PHASE4E_GPU_LIB=str(GPU_DIR.resolve()))
        return env

    def execute(job):
        if mode:
            opt = SimpleNamespace(**vars(job[0]), case_module="phase4e.gpu.case")
            job = (opt, *job[1:])
        return TRIAL(job)

    with patch.object(c, "child_env", environment), patch.object(c.trial, "launch", execute):
        if mode:
            Path("pairs4e/locks").mkdir(parents=True, exist_ok=True)
            (args.output/tag).mkdir()
            save(args.output/tag/"devices.json", list(map(identity, ids)))
        return LAUNCH(args, wave, tag)


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def check_device(task):
    _, job, _ = task
    mode = config(job["arm"])["gpu"]
    return inspect(task, hybrid=bool(mode))


def counters(root):
    manifest = c.load(root/"manifest.json")
    seed = manifest["seed"]
    jobs = [json.loads(s) for s in (root/"times.jsonl").read_text().splitlines()]
    observed, out = [], {}
    for tag in manifest["arms"]:
        cfg = config(tag)
        c.require(cfg == manifest["settings"][tag], tag)
        flags, mode = cfg["flags"], cfg["gpu"]
        out[tag] = {}
        if mode:
            ids = c.load(root/tag/"devices.json")
            c.require(len(ids) == len(set(ids)) == 2, tag)
        for i, name in enumerate(manifest["orders"]):
            path = root/tag/str(seed)/"finish"/name
            tr = c.load(path/"trace.json")
            stats = tr["stats"]
            job, = [r for r in jobs if r["order"] == name and r["arm"] == tag]
            record = {k:v for k,v in stats.items() if k.startswith("e_")}
            for key, value in record.items():
                for prefix, flag in (("e_archive_", "IU_E_ARCHIVE"), ("e_adapt_", "IU_E_ADAPT")):
                    if key.startswith(prefix):
                        c.require(not value or flag in flags, (tag, key))
            if mode:
                dispatch = c.load(path/"dispatch.json")
                slot = (i + seed) % 2
                c.require(identity(dispatch["uuid"]) == ids[slot] and dispatch == tr["gpu4e"]
                          and dispatch["min_items"] == c.load(GPU_DIR/"build.json")["min_items"]
                          and dispatch["batch"] == "adaptive" and job["gpu"] == stats.get("gpu_layouts", 0), path)
                info = audit.verify(tr, mode, dispatch["uuid"], require_dispatch=False)
                observed.append(info)
                record["gpu"] = {k: info[k] for k in ("actual", "requested_ok", "population",
                                                       "placement", "reasons")}
                record["gpu"].update(slot=slot, busy=info["lease"]["busy"],
                                     acquired=info["lease"]["acquired"])
            else:
                c.require("gpu4e" not in tr and not (path/"dispatch.json").exists()
                          and tr["device"] == "cpu" and not job["gpu"] and not stats.get("gpu_layouts"), path)
            out[tag][name] = record
    if observed:
        audit.check_windows(observed)
    return out


def checked(root, jobs):
    save(root/"counters.json", counters(root))
    with patch.object(c, "inspect", check_device):
        AUDIT(root, jobs)
    report, hashes = study.summarize(root, True, hybrid=True)
    save(root/"study.json", dict(sha256=hashes, runs={root.name: report}))


def main():
    if "--arms" not in sys.argv and "--audit-only" not in sys.argv:
        raise SystemExit("Specify --arms finish escape ...")
    with (patch.object(c, "config", config), patch.object(c, "launch", launch),
          patch.object(c, "inputs", inputs), patch.object(c, "audit", checked),
          patch.object(c, "checked_pairs", checked_pairs)):
        c.main()


if __name__ == "__main__":
    main()
