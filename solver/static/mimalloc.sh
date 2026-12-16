#!/usr/bin/env sh
# Build the same pinned upstream allocator on ordinary musl toolchains.
set -eu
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
