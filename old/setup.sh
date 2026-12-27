#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

for tool in git uv cargo cc taskset; do
    command -v "$tool" >/dev/null || { echo "Missing $tool (see README.md)" >&2; exit 1; }
done
if [[ ! -f program.md || ! -f solver/Cargo.lock || ! -f data/train/set_000999.json ]]; then
    echo "Run setup.sh inside the extracted IU package." >&2
    exit 1
fi
if [[ -e .git ]] && ! git rev-parse --verify --quiet refs/tags/iu-start >/dev/null; then
    echo "Existing Git repository. Extract the package in a new directory." >&2
    exit 1
fi

[[ -x .venv/bin/python ]] || uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements.txt
export PYTHONPATH=.
.venv/bin/python - <<'PY'
import os
from pathlib import Path
cases = sorted(Path("data/train").glob("set_*.json"))
assert [p.name for p in cases] == [f"set_{i:06d}.json" for i in range(1000)], "Incomplete dataset"
cpus = len(os.sched_getaffinity(0))
assert cpus >= 2, "Allocate at least 2 CPUs"
print(f"{len(cases)} cases, {cpus} CPUs, {cpus // 2} parallel jobs")
PY
taskset -pc "$$"
cargo build --locked --release --manifest-path solver/Cargo.toml
cargo test --locked --release --manifest-path solver/Cargo.toml
.venv/bin/python test/test_checker.py
.venv/bin/python test/test_v27.py

# Only an extracted, standalone package should create its own repository.
if [[ ! -e .git ]] && ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git init -b autoresearch/iu
    git config user.name "IU Autoresearch"
    git config user.email "iu@localhost"
    git add .gitignore README.md program.md setup.sh bench.py checker.py solve.py requirements.txt data solver test
    git commit -q -m "Snapshot IU v27 before experiments"
    git tag iu-start
fi
mkdir -p runs
if [[ ! -e runs/results.tsv ]]; then
    printf 'commit\tstage\tseed\ttotal_WA\tstatus\trun_dir\thypothesis\n' > runs/results.tsv
fi
echo "Ready. See perf/README.md for the benchmark commands."
