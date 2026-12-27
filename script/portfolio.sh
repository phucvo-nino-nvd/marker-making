#!/usr/bin/env bash
# Isolate the CPU order engines from both the 1 mm sheet build and the web helpers.
set -euo pipefail
cd "$(dirname "$0")/.."
./b911_nfp2/build.sh
sha=4871fda5e9a1fc1fdae55e99ab973da59c1080fa
target="$PWD/solver/target/rustification"
if [[ -n "${IU_RUSTIFICATION_BIN:-}" ]]; then
    binary="$IU_RUSTIFICATION_BIN"
else
    if ! git cat-file -e "$sha:old/solver/Cargo.toml" 2>/dev/null; then
        echo "Rustification needs commit $sha in Git history or IU_RUSTIFICATION_BIN pointing to its CPU build." >&2
        exit 1
    fi
    mkdir -p "$target/source"
    git archive "$sha" old/solver old/LICENSE | tar -x -C "$target/source"
    IU_CUDA=0 cargo build --release --locked --manifest-path "$target/source/old/solver/Cargo.toml" \
        --target-dir "$target" --bin nest
    binary="$target/release/nest"
fi
[[ "$("$binary" --print-gap-mm)" == 0 ]] || { echo 'Expected a 0 mm Rustification binary.' >&2; exit 1; }
