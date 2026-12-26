#!/usr/bin/env bash
# Build the fixed-orientation strip kernel. No network or GPU required.
set -euo pipefail
src="$(dirname "$0")"
dest="${CUTTING_LIB_DIR:-$src}"
mkdir -p "$dest"
tmp="$(mktemp "$dest/.libcutting.XXXXXXXX")"
"${CXX:-c++}" -std=c++17 -O3 -DNDEBUG -Wall -Wextra -fPIC -shared -pthread \
  "$src/kernel.cpp" -o "$tmp"
mv -f "$tmp" "$dest/libcutting.so"
