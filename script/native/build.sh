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
case "${CUTTING_BACKEND:-cpp}" in
  cpp)
    cpu=("${CXX:-c++}" -std=c++17 -O3 -DNDEBUG -Wall -Wextra -fPIC -shared -pthread)
    build_library libcutting "${cpu[@]}" "$src/kernel.cpp"
    build_library libpopulation "${cpu[@]}" -march=native "$src/population/repair.cpp"
    ;;
  rust)
    target="${CARGO_TARGET_DIR:-$src/../native-rs/target}"
    flags=()
    if [[ "${CUTTING_AVX2:-0}" == 1 ]]; then
      flags+=(--features population-avx2,profile-avx2)
    fi
    cargo build --locked --release --lib --manifest-path "$src/../native-rs/Cargo.toml" \
      --target-dir "$target" "${flags[@]}"
    tmp="$(mktemp "$dest/.libcutting_rust.XXXXXXXX")"
    install -m 755 "$target/release/libcutting_rust.so" "$tmp"
    mv -f "$tmp" "$dest/libcutting_rust.so"
    ;;
  *) echo 'CUTTING_BACKEND must be cpp or rust' >&2; exit 2 ;;
esac
if [[ "${IU_CUDA:-}" == 1 ]]; then
  build_library libpopulation_cuda "${CUDA_HOME:-/usr/local/cuda}/bin/nvcc" \
    -std=c++17 -O3 -arch=sm_80 -DNDEBUG --shared -Xcompiler=-fPIC -lineinfo "$src/population/fragment.cu"
fi
