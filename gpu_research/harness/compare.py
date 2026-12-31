#!/usr/bin/env python3
"""Compare matched replay outputs. Numeric tolerance is a diagnostic, not a quality proof."""
import argparse
import json
import math
from pathlib import Path
from struct import iter_unpack, unpack_from


def compare(ref, test, atol, rtol):
    a, b = ref.read_bytes(), test.read_bytes()
    tag = a[:8]
    if tag not in (b"IUSLOT01", b"IUCOMP01"):
        raise ValueError(f"unknown output format for {ref}")
    slots = tag == b"IUSLOT01"
    header = 16 + (36 if slots else 52)
    if len(a) < header or a[:header] != b[:header]:
        raise ValueError(f"mismatched input fingerprint or parameters for {test}")
    summary = {"file": test.name, "reference": ref.name, "byte_equal": a == b}
    if slots:
        layouts, objects = unpack_from("<ii", a, 16 + 3 * 4)
        if len(a) != header + 8 * layouts * objects or len(b) != len(a):
            raise ValueError(f"invalid result byte count for {test}")
        summary.update(kind="slots", ok=a == b, results=objects * layouts,
                       mismatched_results=sum(a[i:i+8] != b[i:i+8] for i in range(header, len(a), 8)))
        return summary

    _, _, pieces, _, _, lanes, steps = unpack_from("<7i", a, 16)
    scores = header + lanes * pieces * 16
    if len(a) != scores + lanes * 8 or len(b) != len(a):
        raise ValueError(f"invalid pose/score byte count for {test}")
    metrics = {name: {"max_abs": 0., "over_tolerance": 0, "nonfinite": 0}
               for name in ("x", "y", "angle", "energy", "worst")}
    kinds = 0
    for start, end, fmt, names in ((header, scores, "<3fi", ("x", "y", "angle")),
                                    (scores, len(a), "<2f", ("energy", "worst"))):
        for aa, bb in zip(iter_unpack(fmt, a[start:end]), iter_unpack(fmt, b[start:end])):
            if start == header:
                kinds += aa[3] != bb[3]
            for field, av, bv in zip(names, aa, bb):
                m = metrics[field]
                if not (math.isfinite(av) and math.isfinite(bv)):
                    m["nonfinite"] += 1
                    continue
                delta = abs(av - bv)
                m["max_abs"] = max(m["max_abs"], delta)
                m["over_tolerance"] += delta > atol + rtol * abs(av)
    ok = not kinds and all(not (m["over_tolerance"] or m["nonfinite"]) for m in metrics.values())
    summary.update(kind="compress", ok=ok, steps=steps, metrics=metrics,
                   kind_mismatch=kinds, atol=atol, rtol=rtol)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--atol", type=float, default=1e-5)
    parser.add_argument("--rtol", type=float, default=1e-5)
    parser.add_argument("--reference-repeat", type=int, help="e.g. 0 for within-run variation")
    a = parser.parse_args()
    if any(not math.isfinite(t) or t < 0 for t in [a.atol, a.rtol]):
        parser.error("invalid tolerances")
    base = {p.name for p in a.baseline.glob("*.bin")}
    test = {p.name for p in a.candidate.glob("*.bin")}
    if not test or (a.reference_repeat is None and base != test):
        parser.error("missing or unmatched .bin outputs")
    ok = True
    for name in sorted(test):
        reference = name
        if a.reference_repeat is not None:
            reference = f"{name.rsplit('.', 2)[0]}.{a.reference_repeat}.bin"
        if reference not in base:
            parser.error(f"missing reference {reference}")
        result = compare(a.baseline / reference, a.candidate / name, a.atol, a.rtol)
        print(json.dumps(result, allow_nan=False))
        ok &= result["ok"]
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
