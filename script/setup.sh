#!/usr/bin/env bash
# Build both web tasks and the bench.py command line tools from a single source tree.
set -euo pipefail
CDPATH= cd -- "$(dirname "$0")/.."

for tool in uv cargo cc c++ ar; do
    command -v "$tool" >/dev/null || { echo "Missing $tool (see README.md)" >&2; exit 1; }
done

[[ -x .venv/bin/python ]] || uv venv --python "${IU_PYTHON_VERSION:-3.12}" .venv
uv pip install --python .venv/bin/python -r requirements.txt
./script/native/build.sh
./script/portfolio.sh

# The two nest binaries have different compile-time gaps. A train build must
# never overwrite the orders binary (or the strip and turn helpers).
build=(cargo build --locked --release --manifest-path solver/Cargo.toml)
"${build[@]}" --target-dir solver/target --bins
"${build[@]}" --target-dir solver/target-train --bin nest --features train-gap-1mm
.venv/bin/python - <<'PY'
from perf.gap import require_gap
require_gap("solver/target/release/nest", 0)
require_gap("solver/target-train/release/nest", 1)
PY
mkdir -p runs
echo "Ready. Python: .venv/bin/python. Orders (0 mm): solver/target/release/nest. Sheets (1 mm): solver/target-train/release/nest."
