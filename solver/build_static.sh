#!/usr/bin/env sh
# Build the portable x86_64 Linux executable. Run from any directory.
set -eu
cd "$(dirname "$0")"

NEST_STATIC_ALLOCATOR=${NEST_STATIC_ALLOCATOR:-mimalloc}
export NEST_STATIC_ALLOCATOR
case "$NEST_STATIC_ALLOCATOR" in
    mimalloc|stock) ;;
    *) echo "NEST_STATIC_ALLOCATOR must be mimalloc or stock" >&2; exit 1 ;;
esac

if [ -e /etc/NIXOS ]; then
    # Native gcc links Cargo's host tools. The prefixed gcc links the solver.
    set -- -c sh static/build-musl.sh "$@"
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
    exec nix --extra-experimental-features 'nix-command flakes' shell \
        nixpkgs#rustup nixpkgs#gcc nixpkgs#pkgsStatic.stdenv.cc nixpkgs#binutils "$@"
fi

exec sh static/build-musl.sh "$@"
