#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
cuda="${CUDA_HOME:-/usr/local/cuda}"
tmp="$(mktemp -d)"
trap 'rm -f "$tmp/replay.inc"; rmdir "$tmp"' EXIT
python3 "$here/instrument.py" --replay "$tmp/replay.inc"
"${CXX:-c++}" -std=c++17 -O3 -Wall -Wextra -I"$here/../../solver/cuda" \
    -I"$cuda/include" -I"$tmp" "$here/replay.cpp" -L"$cuda/lib64/stubs" \
    -L"$cuda/lib64" -lcuda -ldl -o "${1:?usage: build.sh /path/to/replay}"
