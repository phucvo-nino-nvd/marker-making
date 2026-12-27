#!/usr/bin/env bash
# Install shared Python dependencies and build the 0 mm orders solver for bench.py.
set -euo pipefail
CDPATH= cd -- "$(dirname "$0")/.."

for tool in uv cargo cc; do
    command -v "$tool" >/dev/null || { echo "Missing $tool (see README.md)" >&2; exit 1; }
done

[[ -x .venv/bin/python ]] || uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
cargo build --locked --release --manifest-path old/solver/Cargo.toml --target-dir old/solver/target
mkdir -p old/runs
echo "Ready. Python: .venv/bin/python. Orders solver: old/solver/target/release/nest."
