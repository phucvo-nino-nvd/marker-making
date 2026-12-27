#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
dest="${FINAL_LIB_DIR:-$here/../target/release}"
mkdir -p "$dest"
tmp="$(mktemp "$dest/.marker-nest.XXXXXXXX")"
trap 'rm -f "$tmp"' EXIT
"${CXX:-c++}" -std=c++20 -O3 -mavx2 -mfma -mbmi -pthread "$here/kernel.cpp" -o "$tmp"
chmod 755 "$tmp"
mv -f "$tmp" "$dest/marker-nest"

if [[ "${1:-}" == --large-sets ]]; then
    cargo="${CARGO:-$(command -v cargo || printf '%s' "$HOME/.cargo/bin/cargo")}"
    "$cargo" build --manifest-path "$here/../Cargo.toml" --locked --release --bin strip --bin turn --target-dir "$here/../target"
    if [[ ! "$dest" -ef "$here/../target/release" ]]; then
        install -m 755 "$here/../target/release/strip" "$dest/strip"
        install -m 755 "$here/../target/release/turn" "$dest/turn"
    fi
    tmp="$(mktemp "$dest/.librows.XXXXXXXX")"
    "${CXX:-c++}" -std=c++20 -O3 -DNDEBUG -fPIC -shared -pthread "$here/rows.cpp" -o "$tmp"
    chmod 755 "$tmp"
    mv -f "$tmp" "$dest/librows.so"
fi
