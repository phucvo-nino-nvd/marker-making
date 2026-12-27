#!/usr/bin/env sh
# Build the static solver directly or via script/build.sh.
set -eu
script_dir=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
cd "$script_dir/../../solver"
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
        sh "$script_dir/mimalloc.sh" "$scratch" "$CC_x86_64_unknown_linux_musl"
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
