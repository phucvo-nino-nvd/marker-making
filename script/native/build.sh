#!/usr/bin/env bash
# Build the geometry and population kernels next to the Python bindings.
set -euo pipefail
src=$(CDPATH= cd -- "$(dirname "$0")/../../solver/cutting/native" && pwd)
dest="${CUTTING_LIB_DIR:-$src}"
mkdir -p "$dest"
build_library() {
  local name="$1" tmp
  shift
  tmp="$(mktemp "$dest/.$name.XXXXXXXX")"
  "$@" -o "$tmp"
  mv -f "$tmp" "$dest/$name.so"
}
cpu=("${CXX:-c++}" -std=c++17 -O3 -DNDEBUG -Wall -Wextra -fPIC -shared -pthread)
build_library libcutting "${cpu[@]}" "$src/kernel.cpp"
build_library libpopulation "${cpu[@]}" -march=native "$src/population/repair.cpp"
if [[ "${IU_CUDA:-}" == 1 ]]; then
  build_library libpopulation_cuda "${CUDA_HOME:-/usr/local/cuda}/bin/nvcc" \
    -std=c++17 -O3 -arch=sm_80 -DNDEBUG --shared -Xcompiler=-fPIC -lineinfo "$src/population/fragment.cu"
fi
