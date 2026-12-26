#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source .gpu/env.sh
for v in "$@"; do
  [[ "$v" =~ ^(baseline|warp|slots|update|combined|counts|cache|inactive)$ ]] || exit 2
  d=".gpu/fatbins/$v"
  python3 gpu_research/candidates/generate.py --variant "$v" --out "$d"
  for name in slots compress; do
    "$CUDA_HOME/bin/nvcc" --fatbin --std=c++17 -O3 -arch=sm_80 -I solver/cuda -Xptxas=-v "$d/$name.cu" -o "$d/$name.fatbin" 2>".gpu/logs/$v-$name.ptxas"
  done
  sha256sum "$d"/*.fatbin
done
