#!/usr/bin/env sh
# Install the 1 mm fixed-sheet submission on its target platform. Other hosts
# build the same Rust features for their native target.
set -eu
script_dir=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
cd "$script_dir/../solver"
if [ "$(uname -s):$(uname -m)" = Linux:x86_64 ]; then
  export NEST_STATIC_ALLOCATOR="${NEST_STATIC_ALLOCATOR:-mimalloc}"
  case "$NEST_STATIC_ALLOCATOR" in
    mimalloc|stock) ;;
    *) echo "NEST_STATIC_ALLOCATOR must be mimalloc or stock" >&2; exit 1 ;;
  esac

  if [ -e /etc/NIXOS ]; then
    # Native gcc links Cargo's host tools. The prefixed gcc links the solver.
    set -- -c sh "$script_dir/static/build-musl.sh" "$@"
    if [ "$NEST_STATIC_ALLOCATOR" = mimalloc ] && [ -z "${NEST_MIMALLOC_LIB_DIR:-}" ]; then
      version=$(nix --extra-experimental-features 'nix-command flakes' eval --raw nixpkgs#pkgsStatic.mimalloc.version)
      if [ "$version" = 3.5.3 ]; then
        package=$(nix --extra-experimental-features 'nix-command flakes' build \
          --no-link --print-out-paths nixpkgs#pkgsStatic.mimalloc)
        export NEST_MIMALLOC_LIB_DIR="$package/lib"
      else
        set -- nixpkgs#cmake nixpkgs#curl "$@"
      fi
    fi
    nix --extra-experimental-features 'nix-command flakes' shell \
      nixpkgs#rustup nixpkgs#gcc nixpkgs#pkgsStatic.stdenv.cc nixpkgs#binutils "$@"
  else
    sh "$script_dir/static/build-musl.sh" "$@"
  fi

  staged=$(mktemp bin/.nest.XXXXXX)
  trap 'rm -f "$staged"' EXIT
  install -m 755 bin/nest-static "$staged"
  mv -f "$staged" bin/nest
  echo "built solver/bin/nest"
  exit 0
fi
# Portable by default; set RUSTFLAGS="-C target-cpu=native" for a faster local build.
export RUSTFLAGS="${RUSTFLAGS:-}"
set -- build --locked --release --bin nest --features train-gap-1mm --target-dir target-train "$@"
if command -v cargo >/dev/null 2>&1; then
  cargo "$@"
else
  nix shell nixpkgs#rustc nixpkgs#cargo nixpkgs#gcc -c cargo "$@"
fi
mkdir -p bin
cp target-train/release/nest bin/nest
echo "built solver/bin/nest"
