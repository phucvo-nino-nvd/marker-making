#!/usr/bin/env bash
# Build the CPU solver in this directory, independent of the web application's binaries.
set -euo pipefail
cd "$(dirname "$0")"
export FINAL_LIB_DIR="$PWD/solver/target/release"
export PATH="$HOME/.cargo/bin:$PATH"
mkdir -p "$FINAL_LIB_DIR"
bash solver/finals/build.sh
bash solver/finals/population/build.sh
(
    cd solver/finals
    compile_library() {
        local library=$1
        shift
        "${CXX:-c++}" -std=c++17 -O3 -Wall -Wextra -fPIC -shared "$@" -o "$FINAL_LIB_DIR/$library.so"
    }
    # The run retained both names. Use the original basenames in the ELF file tables.
    cmp dean_planes.cpp planes.cpp
    cmp dean_guard.cpp guard.cpp
    compile_library libdean planes.cpp
    compile_library libguard guard.cpp
    compile_library libreduced reduced.cpp
    compile_library libtxnfp nfp.cpp guard.cpp
)
cargo build --manifest-path solver/Cargo.toml --bin strip --release --locked \
    --target-dir "$PWD/solver/target" -j "${CARGO_BUILD_JOBS:-2}"
"${CXX:-c++}" -std=c++20 -O3 -mavx2 -mfma -mbmi -pthread solver/finals/nest.cpp -o "$FINAL_LIB_DIR/nest"
printf 'Built B911 + NFP2 in %s\n' "$FINAL_LIB_DIR"
