"""Run paired 4D experiments using the audited 4C finish launcher and checker."""
import json
from pathlib import Path
from unittest.mock import patch

from phase4c import campaign as c

FEATURES = ("region", "escape", "layout")
_inputs, _child_env, _launch = c.inputs, c.child_env, c.launch


def config(tag):
    # 'finish' denotes 4C cpu+rust here. Do not compare this to a 4A finish wave.
    parts = [] if tag == "finish" else tag.split("+")
    if len(parts) != len(set(parts)) or not set(parts) <= set(FEATURES):
        raise ValueError(f"Invalid 4D arm {tag}")
    return dict(lib="pairs4c/cpu", rust=True, flags={
        "IU_D_" + name.upper(): str(int(name in parts)) for name in FEATURES
    })


def inputs():
    hashes = _inputs()
    for folder in ("phase4d", "phase4c/cli"):
        for path in sorted(Path(folder).glob("*.py")):
            hashes[str(path)] = c.sha(path)
    return hashes


def launch(args, wave, tag):
    # One arm per wave, with an independent environment per child process.
    flags = config(tag)["flags"]

    def child_env(*args, **kwargs):
        env = _child_env(*args, **kwargs)
        for name in list(env):
            if name.startswith("IU_D_"):
                del env[name]
        env.update(flags)
        return env

    with patch.object(c, "child_env", child_env):
        return _launch(args, wave, tag)


def counters(folder):
    m = c.load(folder/"manifest.json")
    out = {}
    for tag in m["arms"]:
        cfg = config(tag)
        c.require(cfg == m["settings"][tag], tag)
        out[tag] = {}
        for name in m["orders"]:
            path = folder/tag/str(m["seed"])/"finish"/name/"trace.json"
            stats = c.load(path)["stats"]
            measured = {k:v for k,v in stats.items() if k.startswith(("region_", "layout4d_"))}
            for k, value in measured.items():
                flag = "IU_D_REGION" if k.startswith("region_") else "IU_D_LAYOUT"
                c.require(not value or cfg["flags"][flag]=="1", f"{tag} leaked {k}")
            out[tag][name] = measured
    (folder/"counters.json").write_text(json.dumps(out,indent=2,allow_nan=False)+"\n")


def main():
    # Keep the original command and the production CLI free of experimental defaults.
    import sys
    if "--arms" not in sys.argv and "--audit-only" not in sys.argv:
        raise SystemExit("Specify --arms finish region escape layout or a subset")
    audit = c.audit

    def checked(root, jobs):
        audit(root, jobs)
        counters(root)

    with (patch.object(c, "config", config), patch.object(c, "launch", launch),
          patch.object(c, "inputs", inputs), patch.object(c, "audit", checked)):
        c.main()


if __name__ == "__main__":
    main()
