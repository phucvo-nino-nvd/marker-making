"""Host-side invariants for the source generator and the three reduction trees."""

from itertools import combinations
from pathlib import Path
from random import Random
from struct import Struct
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from . import generate
else:
    import generate


class GenerationTests(unittest.TestCase):
    def test_independent_variants_and_fallback(self):
        def sources(directory):
            return tuple((directory / name).read_bytes() for name in generate.SOURCE_HASHES)

        pristine = sources(generate.CUDA)
        with TemporaryDirectory() as tmp:
            outputs = {}
            for name in generate.VARIANTS:
                directory = Path(tmp) / name
                generate.generate(name, directory)
                outputs[name] = sources(directory)
        self.assertEqual(outputs["baseline"], pristine)
        self.assertEqual(outputs["slots"][0], pristine[0])
        self.assertEqual(outputs["combined"][1], outputs["slots"][1])
        self.assertNotEqual(outputs["slots"][1], pristine[1])
        for name in ("warp", "update"):
            self.assertEqual(outputs[name][1], pristine[1])
            self.assertNotEqual(outputs[name][0], pristine[0])
        for name, (compress, slots) in outputs.items():
            warp = name in ("warp", "combined")
            update = name in ("update", "combined")
            self.assertEqual(compress.count(b"__shfl_sync("), 4 if warp else 0)
            self.assertEqual(compress.count(b"e > worst"), 1)
            self.assertEqual(b"float value = sum + 4.f * sq(mx);" in compress, update)
            self.assertEqual(slots.count(b"__reduce_min_sync("), 3 if name in ("slots", "combined") else 1)
        self.assertEqual(sources(generate.CUDA), pristine)

    def test_source_guard(self):
        with self.assertRaises(ValueError):
            generate.generate("warp", generate.CUDA)
        with self.assertRaises(ValueError):
            generate.render("compress.cu", b"// modified", "warp")


def indexed_winner(values):
    errors = list(values)
    owners = list(range(32))
    for shift in (16, 8, 4, 2, 1):
        for i in range(shift):  # Only these lanes can contribute to lane zero.
            if errors[i + shift] > errors[i]:
                errors[i] = errors[i + shift]
                owners[i] = owners[i + shift]
    return owners[0]


fp = Struct("f")


def add32(a, b):
    return fp.unpack(fp.pack(a + b))[0]


def update_tree(push, warp_tail):
    rows = [(0.0, 0.0)] * 256

    def combine(x, y):
        return add32(x[0], y[0]), max(x[1], y[1])

    for k, pair in enumerate(push):
        rows[k % 256] = combine(rows[k % 256], pair)
    for j in (128, 64, 32, 16, 8, 4, 2, 1):
        if warp_tail and j == 32:
            regs = [combine(rows[t], rows[t + 32]) for t in range(32)]
            for shift in (16, 8, 4, 2, 1):
                regs = [combine(x, regs[t + shift] if t + shift < 32 else x)
                        for t, x in enumerate(regs)]
            return regs[0]
        for t in range(j):
            rows[t] = combine(rows[t], rows[t + j])
    return rows[0]


class ReductionTests(unittest.TestCase):
    def test_strict_ties(self):
        # A down-shuffle tree breaks ties in bit-reversed lane order.
        order = sorted(range(32), key=lambda i: f"{i:05b}"[::-1])
        for a, b in combinations(range(32), 2):
            values = [-0.6] * 32
            values[a] = values[b] = -0.125
            self.assertEqual(indexed_winner(values), max(order, key=values.__getitem__))
        self.assertEqual(indexed_winner([0.0] * 32), 0)

    def test_update_fp32_order(self):
        rng = Random(91)
        for n in (1, 31, 32, 33, 64, 65, 127, 255, 256, 257, 4096):
            push = [(2.0 ** rng.randrange(-30, 30), rng.randrange(128)) for _ in range(n)]
            self.assertEqual(update_tree(push, True), update_tree(push, False))

    def test_unsigned_slot_key(self):
        rng = Random(12)
        mask = (1 << 32) - 1
        invalid = (1 << 64) - 1
        cases = [[invalid] * 32, [mask, mask + 1] + [invalid] * 30]
        for active in (1, 8, 31, 32):
            for _ in range(50):
                keys = [(rng.choice([0, 1, 1 << 31, mask]) << 32) | rng.getrandbits(32)
                        for _ in range(active)]
                cases.append(keys + [invalid] * (32 - active))
        for keys in cases:
            hi = min(x >> 32 for x in keys)
            lo = min((x & mask) if x >> 32 == hi else mask for x in keys)
            self.assertEqual((hi << 32) | lo, min(keys))


if __name__ == "__main__":
    unittest.main()
