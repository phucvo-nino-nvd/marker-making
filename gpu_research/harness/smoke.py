#!/usr/bin/env python3
"""Write two tiny synthetic inputs. These are launch tests, never benchmark evidence."""
from pathlib import Path
from struct import pack
import argparse


def slots():
    rows, width, capacity, layouts, objects = 48, 120, 16, 4, 16
    head = pack("<9i", rows, width, capacity, layouts, objects, 1, 7, 1, 0)
    initial = pack("<HH", 0, width) * rows + bytes(4 * rows * (capacity - 1))
    lengths = pack("<i", 1) * rows
    form = pack("<iii", 0, 7, 10)
    sections = b"".join(pack("<4H", 0, 10, i, 0) for i in range(7))
    picks = pack("<4H", 0, 1, 0, 0) * (layouts * objects)
    return b"IUSLOT01" + head + initial + lengths + form + sections + picks


def compress():
    n = 17
    head = pack("<7iI5f", 1, 4, 2, 4, n*n, 12, 32, 42, 30., 20., 2., 1., 8.)
    shape = pack("<7i4f", 0, 4, 0, 4, 0, n, n, -8., -8., .14, 0.)
    points = pack("<8f", -5., -5., 5., -5., 5., 5., -5., 5.)
    poses = pack("<3fi3fi", 6., 8., 0., 0, 15., 8., 0., 0)
    pairs = pack("<8i", 0, 0, 0, 1, 1, 0, 1, 1)
    return b"IUCOMP01" + head + shape + points + poses + pairs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    out = parser.parse_args().target
    out.mkdir(parents=True, exist_ok=True)
    for kind, data in (("slots", slots()), ("compress", compress())):
        with (out / f"smoke-{kind}.iug").open("xb") as f:
            f.write(data)
