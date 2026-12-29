"""Check the native search ABI against the C++ reference on small fixed workloads.

Build both libraries, then run ./script/run.sh test test/test_native_rust.py.
CUTTING_LIB_DIR contains libcutting_rust.so. CUTTING_REFERENCE_DIR defaults
to the same directory and contains libcutting.so. No Python solver imports
are needed, and each backend owns a separate, fresh geometry handle.
"""
import ctypes as ct
import os
import time
import unittest
from itertools import chain
from pathlib import Path

NATIVE = Path(__file__).resolve().parents[1] / "solver" / "target" / "native"
RUST_DIR = Path(os.environ.get("CUTTING_LIB_DIR", NATIVE))
CPP_DIR = Path(os.environ.get("CUTTING_REFERENCE_DIR", RUST_DIR))
EPS = 1e-8
SENTINEL = -1234567.0
BUDGET = 5.0


def load(path):
    lib = ct.CDLL(str(path.resolve()))
    i, f, p = ct.c_int, ct.c_double, ct.c_void_p
    lib.iu_create.argtypes = [f, i, p, p]
    lib.iu_create.restype = p
    lib.iu_destroy.argtypes = [p]
    lib.iu_destroy.restype = None
    lib.iu_search.argtypes = [p, i, p, p, ct.c_uint64, i, i, f, p, p]
    lib.iu_search.restype = i
    return lib


def rect(w, h):
    return ((0, 0), (w, 0), (w, h), (0, h))


def array(ctype, iterable):
    values = tuple(iterable)
    return (ctype * len(values))(*values)


def create(lib, width, shapes):
    counts = array(ct.c_int, map(len, shapes))
    points = array(ct.c_double, (c for ring in shapes for pt in ring for c in pt))
    return lib.iu_create(width, len(shapes), counts, points)


def search(lib, width, shapes, items, initial, seed, style, levels, seconds):
    handle = create(lib, width, shapes)
    if not handle:
        raise AssertionError(f"{lib._name} rejected the shape catalogue")
    try:
        n = len(items)
        data = array(ct.c_int, chain.from_iterable(items))
        poses = None if initial is None else array(ct.c_double, chain.from_iterable(initial))
        out = array(ct.c_double, [SENTINEL] * (3 * n))
        stats = array(ct.c_double, [SENTINEL] * 4)
        start = time.monotonic()
        code = lib.iu_search(handle, n, data, poses, seed, style, levels, seconds, out, stats)
        elapsed = time.monotonic() - start
        if seconds > 0 and elapsed >= seconds:
            raise AssertionError(f"{lib._name} reached its deadline. Fixed-work comparison inconclusive")
        return code, tuple(out), tuple(stats)
    finally:
        lib.iu_destroy(handle)


class NativeRustParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        paths = [CPP_DIR / "libcutting.so", RUST_DIR / "libcutting_rust.so"]
        for path in paths:
            if not path.is_file():
                if "CUTTING_REFERENCE_DIR" in os.environ:
                    raise FileNotFoundError(path)
                raise unittest.SkipTest(f"Native comparison needs both builds. Missing {path}")
        cls.cpp, cls.rust = map(load, paths)

    def compare(self, width, shapes, items, style, initial=None, *, seed=411,
                levels=8, seconds=BUDGET, expected=1, rectangles=False):
        results = [search(lib, width, shapes, items, initial, seed, style, levels, seconds)
                   for lib in (self.cpp, self.rust)]
        for code, output, stats in results:
            self.assertEqual(code, expected)
            if code != 1:
                self.assertEqual(output, (SENTINEL,) * (3 * len(items)))
                self.assertEqual(stats, (SENTINEL,) * 4)
                continue
            groups, boxes = {}, []
            for i, (shape, angle, locked, group) in enumerate(items):
                x, y, deg = output[3*i:3*i+3]
                xs, ys = zip(*shapes[shape])
                right, top = x + max(xs) - min(xs), y + max(ys) - min(ys)
                self.assertGreaterEqual(min(x, y), -EPS)
                self.assertLessEqual(top, width + EPS)
                self.assertIn(deg, (0, 180))
                if angle >= 0:
                    self.assertEqual(deg, angle * 180)
                if locked:
                    self.assertAlmostEqual(x, initial[i][0], delta=EPS)
                    self.assertAlmostEqual(y, initial[i][1], delta=EPS)
                    self.assertEqual(deg, initial[i][2])
                if group >= 0:
                    self.assertEqual(deg, groups.setdefault(group, deg))
                if rectangles:
                    for x0, y0, x1, y1 in boxes:
                        self.assertTrue(right <= x0 + EPS or x1 <= x + EPS or
                                        top <= y0 + EPS or y1 <= y + EPS)
                    boxes.append((x, y, right, top))
        (_, cpp, ref_counts), (_, rust, counts) = results
        for i, (a, b) in enumerate(zip(cpp, rust)):
            self.assertAlmostEqual(a, b, delta=EPS, msg=f"pose {i // 3}, axis {i % 3}")
        self.assertEqual(ref_counts, counts, "probes, pairs, profiles, evaluations")
        return rust, counts

    def test_construction_and_polished_variants(self):
        shapes = [((0, 0), (4, 0), (4, 1), (1, 1), (1, 4), (0, 4)),
                  ((1, 1), (1, 4), (5, 1), (1, 1)), rect(3, 2)]
        items = [(0, -1, 0, 0), (1, -1, 0, 0), (1, -1, 0, -1),
                 (2, 1, 0, -1), (0, -1, 0, -1), (2, 0, 0, -1)]
        for style in [*range(10), 15, 17, 18, 19, *range(20, 30)]:
            with self.subTest(style=style):
                _, counts = self.compare(7, shapes, items, style, levels=13, seed=2**64-1)
                self.assertGreater(min(counts[:3]), 0)

    def test_warm_search_with_locks_and_groups(self):
        shapes = [rect(10, 6), rect(9, 6), rect(8, 5), rect(7, 6)]
        items = [(0, 1, 1, 0), (1, -1, 0, 0), (2, -1, 0, -1), (3, -1, 0, -1)]
        initial = [(0, 0, 180), (10, 0, 180), (19, 0, 0), (27, 0, 0)]
        for style in (2, 10, 11, 12, 13, 14):
            with self.subTest(style=style):
                _, counts = self.compare(10, shapes, items, style, initial, rectangles=True)
                if style >= 10:
                    self.assertGreater(counts[3], 0)
                if style == 13:
                    self.assertGreater(counts[0], 0)

    def test_reconcile_overlapping_input(self):
        output, _ = self.compare(5, [rect(2, 2)], [(0, 0, 1, -1), (0, 0, 0, -1)],
                                 11, [(0, 0, 0), (1, 0, 0)], seed=4, levels=3, rectangles=True)
        self.assertAlmostEqual(output[3], 2., delta=EPS)

    def test_mixed_angles_and_concave_pieces(self):
        # Repeated equal keys cross libstdc++'s small-array sort threshold.
        shapes = [((0, 0), (5, 0), (4, 1), (2, 1), (1, 4), (0, 4)),
                  ((0, 0), (4.5, 0), (3, 2.5), (1, 3)),
                  ((0, 0), (3, 0), (3, 5.5), (1, 4), (0, 2)),
                  ((0, 0), (4, 0), (4, 1), (2, 1), (2, 2.5), (0, 2.5))]
        items = [(i % 4, -1, 0, -1) for i in range(20)]
        self.compare(10, shapes, items, 0, levels=24)
        out, _ = self.compare(10, shapes, items, 4, levels=24)
        initial = list(zip(out[::3], out[1::3], out[2::3]))
        for style in (10, 11, 12, 13, 14):
            with self.subTest(warm=style):
                self.compare(10, shapes, items, style, initial, levels=4)
        overlap = initial.copy()
        overlap[4] = overlap[0]
        self.compare(10, shapes, items, 11, overlap, levels=4)

    def test_contact_and_strip_tolerances(self):
        # The two complementary triangles have overlapping boxes even at
        # exact contact. A small shift crosses the profile, not a box edge.
        triangle = ((0, 0), (4, 0), (0, 2))
        items = [(0, 0, 1, -1), (0, 1, 1, -1)]
        for shift, status in ((0., 1), (0.5 * EPS, 1), (2 * EPS, 0)):
            with self.subTest(shift=shift):
                self.compare(2, [triangle], items, 0,
                             [(1., 0., 0), (1. - shift, 0., 180)], expected=status)
                self.compare(2, [rect(4, 2)], items[:1], 0,
                             [(0., shift, 0)], expected=status)

    def test_periodic_rows(self):
        for turn, grouped in [(0, False), (-1, False), (-1, True)]:
            items = [(0, turn, 0, i // 2 if grouped else -1) for i in range(8)]
            with self.subTest(turn=turn, grouped=grouped):
                out, _ = self.compare(20, [rect(10, 10)], items, 16,
                                      seed=303, levels=40, rectangles=True)
                self.assertAlmostEqual(max(out[::3]) + 10., 40., delta=EPS)

    def test_sparse_catalogue(self):
        self.compare(3, [rect(2, 2)] * 257, [(0, 0, 0, -1), (256, 1, 0, -1)],
                     0, rectangles=True)

    def test_expired_budget(self):
        # Immediate expiration exercises deterministic early exits. Positive
        # budgets above are generous guards for small iteration-limited calls.
        items = [(0, 0, 0, -1)] * 8
        self.compare(20, [rect(10, 10)], items, 16, seconds=0., expected=0)
        initial = [(10 * i, 0, 0) for i in range(8)]
        for style in range(10, 15):
            with self.subTest(style=style):
                _, counts = self.compare(20, [rect(10, 10)], items, style, initial,
                                         seconds=0., rectangles=True)
                self.assertEqual(counts[3], 0)

    def test_invalid_and_infeasible_inputs(self):
        shapes = [rect(3, 2)]
        item = (0, 0, 0, -1)
        for style in range(10, 15):
            with self.subTest(missing_initial=style):
                self.compare(2, shapes, [item], style, expected=-1)
        for bad in [(0, -2, 0, -1), (0, 0, 1, -1), (1, 0, 0, -1), (0, 0, 0, 1)]:
            with self.subTest(item=bad):
                self.compare(2, shapes, [bad], 0, expected=-1)
        self.compare(1, shapes, [item], 0, expected=-1)
        self.compare(2, shapes, [item], 0, levels=0, expected=-1)
        self.compare(2, shapes, [item], 16, [(0, 0, 0)], expected=-1)
        self.compare(2, shapes, [(0, 0, 1, -1)] * 2, 0, [(0, 0, 0)] * 2, expected=0)
        self.compare(2, shapes, [(0, 0, 0, 0), (0, 1, 0, 0)], 0, expected=0)


if __name__ == "__main__":
    unittest.main()
