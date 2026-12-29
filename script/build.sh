#!/usr/bin/env sh
# Install the 1 mm fixed-sheet submission on its target platform. Other hosts
# build the same Rust features for their native target.
set -eu
export PATH="$PATH:$HOME/.cargo/bin"
script_dir=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
cd "$script_dir/../solver"

build_mimalloc() (
    work=$1
    cc=$2
    version=3.5.3
    archive="$work/mimalloc.tar.gz"
    curl --fail --location --silent --show-error \
        "https://codeload.github.com/microsoft/mimalloc/tar.gz/refs/tags/v$version" -o "$archive"
    printf '%s  %s\n' 3b4a15153a59905995f7070296ed604bb5ccc00cabb8b93446931aff77224d47 "$archive" | sha256sum -c -
    tar -xzf "$archive" -C "$work"
    cmake -S "$work/mimalloc-$version" -B "$work/build" -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_C_COMPILER="$cc" -DMI_LIBC_MUSL=ON -DMI_NO_OPT_ARCH=ON \
        -DMI_OVERRIDE=ON -DMI_BUILD_STATIC=ON -DMI_BUILD_SHARED=OFF -DMI_BUILD_TESTS=OFF \
        -DMI_BUILD_OBJECT=OFF -DMI_SECURE=OFF
    cmake --build "$work/build" --target mimalloc-static --parallel 2
)

build_musl() (
    target=x86_64-unknown-linux-musl
    toolchain=${RUSTUP_TOOLCHAIN:-1.99.1}
    export CARGO_TARGET_DIR="$PWD/target-static"
    export CARGO_BUILD_JOBS=2
    export RUSTFLAGS="${RUSTFLAGS:-}"

    # Keep this separate build cache out of git when packaging the solver tree.
    mkdir -p "$CARGO_TARGET_DIR"
    if [ ! -e "$CARGO_TARGET_DIR/.gitignore" ]; then
        printf '*\n' > "$CARGO_TARGET_DIR/.gitignore"
    fi

    if command -v x86_64-unknown-linux-musl-gcc >/dev/null 2>&1; then
        linker=x86_64-unknown-linux-musl-gcc
    else
        linker=musl-gcc
    fi
    export CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER="${CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER:-$linker}"
    export CC_x86_64_unknown_linux_musl="${CC_x86_64_unknown_linux_musl:-$CARGO_TARGET_X86_64_UNKNOWN_LINUX_MUSL_LINKER}"

    # A freshly installed Nix rustup may have no default toolchain.
    if ! rustup run "$toolchain" rustc --version >/dev/null 2>&1; then
        rustup toolchain install "$toolchain" --profile minimal
    fi
    rustup target add --toolchain "$toolchain" "$target"
    # Debian's musl-gcc adds an interpreter to static PIE links unless ld is
    # explicitly told to omit it. Pass the flag only on the final target link.
    set -- --locked --release --bin nest --features train-gap-1mm --target "$target" "$@" -- \
        -C link-arg=-Wl,--no-dynamic-linker
    scratch=$(mktemp -d "$CARGO_TARGET_DIR/allocator.XXXXXX")
    trap 'rm -rf "$scratch"' EXIT
    if [ "${NEST_STATIC_ALLOCATOR:-stock}" = mimalloc ]; then
        if [ -z "${NEST_MIMALLOC_LIB_DIR:-}" ]; then
            build_mimalloc "$scratch" "$CC_x86_64_unknown_linux_musl"
            NEST_MIMALLOC_LIB_DIR="$scratch/build"
        fi
        # Link only the final executable to the musl build of mimalloc. Its malloc
        # and free symbols satisfy Rust's system allocator before libc is searched.
        if [ ! -f "$NEST_MIMALLOC_LIB_DIR/libmimalloc.a" ]; then
            echo "Missing $NEST_MIMALLOC_LIB_DIR/libmimalloc.a" >&2
            exit 1
        fi
        set -- "$@" -L "native=$NEST_MIMALLOC_LIB_DIR" -l static:+whole-archive=mimalloc
    fi
    rustup run "$toolchain" cargo rustc "$@"
    binary="$CARGO_TARGET_DIR/$target/release/nest"

    # Stage the exact file we check. The final rename is atomic for readers.
    mkdir -p bin
    staged=$(mktemp bin/.nest-static.XXXXXX)
    trap 'rm -f "$staged"; rm -rf "$scratch"' EXIT
    install -m 755 "$binary" "$staged"

    # Static PIE can have a dynamic section. A runtime interpreter or a shared
    # library dependency would make the executable depend on the build host.
    headers=$(LC_ALL=C readelf -lW "$staged")
    dynamic=$(LC_ALL=C readelf -dW "$staged")
    if printf '%s\n' "$headers" | grep -qw INTERP || printf '%s\n' "$dynamic" | grep -q '(NEEDED)'; then
        echo "The musl executable requires a loader or a shared library." >&2
        exit 1
    fi

    mv -f "$staged" bin/nest-static
    echo "built solver/bin/nest-static"
)

# Nix supplies a cross compiler by re-entering this file in its build environment.
if [ "${1:-}" = --musl ]; then
  shift
  build_musl "$@"
  exit 0
fi

if [ "$(uname -s):$(uname -m)" = Linux:x86_64 ]; then
  export NEST_STATIC_ALLOCATOR="${NEST_STATIC_ALLOCATOR:-mimalloc}"
  case "$NEST_STATIC_ALLOCATOR" in
    mimalloc|stock) ;;
    *) echo "NEST_STATIC_ALLOCATOR must be mimalloc or stock" >&2; exit 1 ;;
  esac

  if [ -e /etc/NIXOS ]; then
    # Native gcc links Cargo's host tools. The prefixed gcc links the solver.
    set -- -c sh "$script_dir/build.sh" --musl "$@"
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
    build_musl "$@"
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
