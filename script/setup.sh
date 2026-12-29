#!/usr/bin/env bash
# Build both web tasks and the bench.py command line tools from a single source tree.
set -euo pipefail
CDPATH= cd -- "$(dirname "$0")/.."

export PATH="$HOME/.cargo/bin:$PATH"
src="$PWD/solver/src/native"
cpu=("${CXX:-c++}" -std=c++17 -O3 -Wall -Wextra -fPIC -shared)
build=(cargo build --locked --release --manifest-path solver/Cargo.toml)

build_library() {
  local name="$1" tmp
  shift
  tmp="$(mktemp "$dest/.$name.XXXXXXXX")"
  "$@" -o "$tmp"
  mv -f "$tmp" "$dest/$name.so"
}

# The geometry and population libraries share the same C++ table layout.
build_cpp() {
    local name="$1"
    shift
    build_library "$name" "${cpu[@]}" -DNDEBUG -pthread "$@" "$src/kernel.cpp"
    build_library libpopulation "${cpu[@]}" -DNDEBUG -pthread -march=native "$@" "$src/population/kernel.cpp"
}

build_native() (
    dest="${CUTTING_LIB_DIR:-$PWD/solver/target/native}"
    mkdir -p "$dest"
    case "${CUTTING_BACKEND:-cpp}" in
      cpp) build_cpp libcutting ;;
      rust)
        target="${CARGO_TARGET_DIR:-$PWD/solver/target/native-rs}"
        flags=()
        if [[ "${CUTTING_AVX2:-0}" == 1 ]]; then
          flags+=(--features population-avx2,profile-avx2)
        fi
        cargo build --locked --release --lib --manifest-path "$src/Cargo.toml" \
          --target-dir "$target" "${flags[@]}"
        tmp="$(mktemp "$dest/.libcutting_rust.XXXXXXXX")"
        install -m 755 "$target/release/libcutting_rust.so" "$tmp"
        mv -f "$tmp" "$dest/libcutting_rust.so"
        ;;
      *) echo 'CUTTING_BACKEND must be cpp or rust' >&2; exit 2 ;;
    esac
)

build_b911() (
    dest="$PWD/solver/target/b911/release"
    mkdir -p "$dest"
    build_cpp libfinal -DIU_B911
    build_library libreduced "${cpu[@]}" "$src/reduced.cpp"
    build_library libtxnfp "${cpu[@]}" "$src/nfp.cpp" "$src/guard.cpp"
    "${CXX:-c++}" -std=c++20 -O3 -mavx2 -mfma -mbmi -pthread "$src/nest.cpp" -o "$dest/nest"
)

build_portfolio() (
    build_b911
    sha=4871fda5e9a1fc1fdae55e99ab973da59c1080fa
    target="$PWD/solver/target/rustification"
    if [[ -n "${IU_RUSTIFICATION_BIN:-}" ]]; then
        binary="$IU_RUSTIFICATION_BIN"
    else
        if ! git cat-file -e "$sha:old/solver/Cargo.toml" 2>/dev/null; then
            echo "Rustification needs commit $sha in Git history or IU_RUSTIFICATION_BIN pointing to its CPU build." >&2
            exit 1
        fi
        # Extract only the CPU source and dependencies, without the archived build script.
        source_dir="$target/$sha"
        mkdir -p "$source_dir"
        git archive "$sha" old/solver/{Cargo.toml,Cargo.lock,src,vendor} old/LICENSE |
            tar -x -C "$source_dir" --exclude='*/contact/outline/gpu.rs' --exclude='*/engine/slices/slots*'
        cargo build --release --locked --manifest-path "$source_dir/old/solver/Cargo.toml" \
            --target-dir "$target" --bin nest
        binary="$target/release/nest"
    fi
    [[ "$("$binary" --print-gap-mm)" == 0 ]] || { echo 'Expected a 0 mm Rustification binary.' >&2; exit 1; }
)

usage="Usage: ./script/setup.sh [--native | --portfolio | --train]"
if (( $# > 1 )); then echo "$usage" >&2; exit 2; fi
case "${1:-}" in
    --native) build_native; exit 0 ;;
    --portfolio)
        build_portfolio
        "${build[@]}" --target-dir solver/target --bin strip -j "${CARGO_BUILD_JOBS:-2}"
        exit 0 ;;
    ""|--train) ;;
    *) echo "$usage" >&2; exit 2 ;;
esac

for tool in uv cargo cc c++ ar; do
    command -v "$tool" >/dev/null || { echo "Missing $tool (see README.md)" >&2; exit 1; }
done

[[ -x .venv/bin/python ]] || uv venv --python "${IU_PYTHON_VERSION:-3.12}" .venv
uv pip install --python .venv/bin/python -r requirements.txt

# The two nest binaries have different compile-time gaps. A train build must
# never overwrite the orders binary (or the strip and turn helpers).
if [[ "${1:-}" != --train ]]; then
    build_native
    build_portfolio
    "${build[@]}" --target-dir solver/target --bins
    .venv/bin/python -c 'from perf.gap import require_gap; require_gap("solver/target/release/nest", 0)'
fi
"${build[@]}" --target-dir solver/target-train --bin nest --features train-gap-1mm
.venv/bin/python -c 'from perf.gap import require_gap; require_gap("solver/target-train/release/nest", 1)'
mkdir -p perf/runs
echo "Ready. See ./script/run.sh --help for commands."
