"""Emit standalone sm_80 kernel candidates from the unmodified e0903e7 sources."""

import argparse
from hashlib import sha256
from pathlib import Path


CUDA = Path(__file__).resolve().parents[2] / "solver" / "cuda"
VARIANTS = ("baseline", "warp", "update", "slots", "combined", "counts", "cache", "inactive")
# Hash LF bytes so a Windows checkout with autocrlf can be used unchanged.
SOURCE_HASHES = {
    "compress.cu": "b75fa2d218070bafe91f38cd83368ef3f491f5307e456fa189b8b1a3fd2440b5",
    "slots.cu": "67c679417482eba78a4a35331514e417c2bc5818a28b1c9929f7d8cee1ced2b1",
}

WARP = """\
    // Keep the original comparison tree, including the left winner on ties.
    // Move only the source index until the winning tuple is known.
    int winner = tid;
#pragma unroll
    for (int shift = 16; shift; shift >>= 1) {
        float e = __shfl_down_sync(0xffffffffu, worst, shift);
        int other = __shfl_down_sync(0xffffffffu, winner, shift);
        if (e > worst) {
            worst = e;
            winner = other;
        }
    }
    // All 32 lanes must participate. Only lane zero consumes the result.
    nx = __shfl_sync(0xffffffffu, nx, winner);
    ny = __shfl_sync(0xffffffffu, ny, winner);
    ra = __shfl_sync(0xffffffffu, ra, winner);
    rb = __shfl_sync(0xffffffffu, rb, winner);
"""

UPDATE = """\
    // Keep the original 256-thread addition order. After the j=64 barrier
    // warp zero can finish j=32..1 in registers, then publish improved.
#pragma unroll
    for (int j = 128; j >= 64; j >>= 1) {
        if (tid < j) {
            energy[tid] += energy[tid + j];
            peak[tid] = fmaxf(peak[tid], peak[tid + j]);
        }
        __syncthreads();
    }
    if (tid < 32) {
        sum = energy[tid] + energy[tid + 32];
        mx = fmaxf(peak[tid], peak[tid + 32]);
#pragma unroll
        for (int j = 16; j; j >>= 1) {
            sum += __shfl_down_sync(0xffffffffu, sum, j);
            mx = fmaxf(mx, __shfl_down_sync(0xffffffffu, mx, j));
        }
    }
"""

SLOTS = """\
    // Lexicographic unsigned min of (score, packed orientation/position).
    // The all-ones sentinel survives a warp with no valid choices.
    unsigned hi = unsigned(x >> 32);
    unsigned score = __reduce_min_sync(0xffffffffu, hi);
    unsigned lo = __reduce_min_sync(0xffffffffu, hi == score ? unsigned(x) : ~0u);
    return (Key(score) << 32) | Key(lo);
"""


def splice(source, begin, end, replacement):
    """Replace a range before its exclusive end marker in a pinned source."""
    first = source.index(begin)
    last = source.index(end, first)
    return source[:first] + replacement + source[last:]


def render(name, original, variant):
    raw = original.replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != SOURCE_HASHES[name]:
        raise ValueError(f"{name} differs from e0903e7, review the source before regenerating")
    source = raw.decode("utf-8")
    if name == "compress.cu":
        if variant in ("warp", "combined"):
            source = splice(source, "    for (int shift = 16;", "    if (!tid) {", WARP)
        if variant in ("update", "combined"):
            source = splice(source, "    for (int j = 128;", "    if (!tid) {", UPDATE)
            # Only thread 0 consumes the final values, before the original
            # barrier protecting the shared flag and the next state update.
            source = source.replace("energy[0]", "sum").replace("peak[0]", "mx")
    elif variant in ("slots", "combined"):
        source = splice(source, "#pragma unroll\n    for (int s = 16;", "}\n// Measure", SLOTS)
    if variant in ("counts","cache","inactive"):
        if __package__:
            from .ampere import gaps, inactive
        else:
            from ampere import gaps, inactive
        if name=="slots.cu" and variant in ("counts","cache"):
            source=gaps(source,variant=="cache")
        if name=="compress.cu" and variant=="inactive":
            source=inactive(source)
    result = source.encode("utf-8")
    return result.replace(b"\n", b"\r\n") if b"\r\n" in original else result


def generate(variant, out):
    """Write the two .cu files to out. Compile them with -I solver/cuda."""
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}")
    out = Path(out).resolve()
    if out == CUDA or CUDA in out.parents:
        raise ValueError("use an output directory outside solver/cuda")
    files = {out / name: render(name, (CUDA / name).read_bytes(), variant)
             for name in SOURCE_HASHES}
    for path in files:
        if path.is_symlink() or (path.exists() and path.stat().st_nlink > 1):
            raise ValueError(f"refusing to overwrite a linked file: {path}")
    out.mkdir(parents=True, exist_ok=True)
    for path, data in files.items():
        path.write_bytes(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="print candidate names")
    parser.add_argument("--variant", choices=VARIANTS)
    parser.add_argument("--out", type=Path, help="output directory for both .cu files")
    args = parser.parse_args()
    if args.list:
        print(*VARIANTS, sep="\n")
    elif args.variant and args.out:
        generate(args.variant, args.out)
    else:
        parser.error("pass --list or --variant NAME --out DIR")


if __name__ == "__main__":
    main()
