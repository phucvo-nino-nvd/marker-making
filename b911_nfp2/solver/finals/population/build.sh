#!/usr/bin/env bash
# Compile the CPU library independently. --cuda adds the optional sm_80 plugin.
set -euo pipefail
cd "$(dirname "$0")"
dest="${FINAL_LIB_DIR:-../../target/release}"
mkdir -p "$dest"
tmp="$(mktemp "$dest/.libpopulation.XXXXXXXX")"
"${CXX:-c++}" -std=c++17 -O3 -march=native -DNDEBUG -Wall -Wextra -fPIC -shared repair.cpp -o "$tmp"
mv -f "$tmp" "$dest/libpopulation.so"
if [[ "${1:-}" == "--cuda" ]]; then
    tmp="$(mktemp "$dest/.libpopulation_cuda.XXXXXXXX")"
    "${CUDA_HOME:-/usr/local/cuda}/bin/nvcc" -std=c++17 -O3 -arch=sm_80 -DNDEBUG \
        --shared -Xcompiler=-fPIC -lineinfo fragment.cu -o "$tmp"
    mv -f "$tmp" "$dest/libpopulation_cuda.so"
fi
