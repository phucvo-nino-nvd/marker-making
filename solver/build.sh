#!/usr/bin/env sh
# Install the verified submission build on its target platform. Other hosts
# build the same Rust features for their native target.
set -eu
cd "$(dirname "$0")"
if [ "$(uname -s):$(uname -m)" = Linux:x86_64 ]; then
  ./build_static.sh "$@"
  staged=$(mktemp bin/.nest.XXXXXX)
  trap 'rm -f "$staged"' EXIT
  install -m 755 bin/nest-static "$staged"
  mv -f "$staged" bin/nest
  echo "built solver/bin/nest"
  exit 0
fi
# Portable by default; set RUSTFLAGS="-C target-cpu=native" for a faster local build.
export RUSTFLAGS="${RUSTFLAGS:-}"
if command -v cargo >/dev/null 2>&1; then
  cargo build --locked --release "$@"
else
  nix shell nixpkgs#rustc nixpkgs#cargo nixpkgs#gcc -c cargo build --locked --release "$@"
fi
mkdir -p bin
cp target/release/nest bin/nest
echo "built solver/bin/nest"
