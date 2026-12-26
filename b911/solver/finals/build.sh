#!/usr/bin/env bash
# Build the fixed-orientation strip kernel. No network or GPU required.
set -euo pipefail
cd "$(dirname "$0")"
dest="${FINAL_LIB_DIR:-../target/release}"
mkdir -p "$dest"
tmp="$(mktemp "$dest/.libfinal.XXXXXXXX")"
"${CXX:-c++}" -std=c++17 -O3 -DNDEBUG -Wall -Wextra -fPIC -shared -pthread \
  kernel.cpp -o "$tmp"
mv -f "$tmp" "$dest/libfinal.so"
