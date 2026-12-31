#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source .gpu/env.sh
v="$1"
[[ "$v" =~ ^(baseline|capture|warp|update|slots|combined|counts|cache|inactive)$ ]] || exit 2
r="$PWD/.gpu"
mkdir -p "$r"/{bin,logs,build,results}
# Keep paths distinct from the tracked solver. Cargo's dependency cache is shared.
d=$(mktemp -d "$r/build/$v.XXXXXXXX")
# Start fresh even if the same candidate was built on an older checkout.
# Do not duplicate Cargo targets or unrelated Cutting Plan artifacts.
mkdir "$d/solver"
tar --exclude='./target' --exclude='./target-static' --exclude='./cutting' \
    --exclude='./bin' -C solver -cf - . | tar -C "$d/solver" -xf -
cp LICENSE "$d/"
case "$v" in
 capture) python3 gpu_research/harness/instrument.py "$d/solver"
          PYTHONPATH=gpu_research/harness python3 gpu_research/gate_trace.py "$d/solver" ;;
 baseline) ;;
 *) python3 gpu_research/candidates/generate.py --variant "$v" --out "$d/solver/cuda" ;;
esac
if [[ "$v" != capture ]] && grep -q '#define CUDA_VERSION 13' "$CUDA_HOME/include/cuda.h"; then
  sed -i '/^#include <cuda.h>/a extern "C" CUresult CUDAAPI cuCtxCreate_v2(CUcontext *, unsigned int, CUdevice);' "$d/solver/cuda/launch.cpp"
fi
export CARGO_TARGET_DIR="$r/target"
manifest="$d/solver/Cargo.toml"
cargo build --locked --release --manifest-path "$manifest" > "$r/logs/build-$v.log" 2>&1 || { tail -30 "$r/logs/build-$v.log"; exit 2; }
cp "$r/target/release/nest" "$r/bin/$v"
sha256sum "$r/bin/$v" | tee "$r/logs/$v.sha256"
if [[ "$v" != capture ]]; then
  tests="$r/logs/device-tests-$v.log"
  cargo test --locked --release --manifest-path "$manifest" -- --ignored --test-threads=1 device_ > "$tests" 2>&1 || { tail -25 "$tests"; exit 3; }
  tail -7 "$tests"
  grep -Fq 'test result: ok. 8 passed; 0 failed' "$tests"
fi
