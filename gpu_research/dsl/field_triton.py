"""Experimental polygon-only GPU signed-distance map. No solver integration."""

import triton
import triton.language as tl


@triton.jit
def signed_field(Shapes, Origins, Vertices, Output, cell, BLOCK: tl.constexpr):
    # Two views of the same 44-byte Outline records, for integer and float fields.
    record = tl.program_id(1) * 11
    start = tl.program_id(0) * BLOCK
    nx = tl.load(Shapes + record + 5)
    ny = tl.load(Shapes + record + 6)
    count = tl.load(Shapes + record + 1)
    if (start < nx * ny) & (count != 0):
        first = tl.load(Shapes + record)
        offset = tl.load(Shapes + record + 4)
        idx = start + tl.arange(0, BLOCK)
        x = tl.load(Origins + record + 7) + (idx % nx).to(tl.float32) * cell
        y = tl.load(Origins + record + 8) + (idx // nx).to(tl.float32) * cell
        dist2 = tl.full((BLOCK,), float("inf"), tl.float32)
        parity = tl.full((BLOCK,), 0, tl.int32)

        # Close the polygon with last -> first. All cells in a program share edges.
        ax = tl.load(Vertices + 2 * (first + count - 1))
        ay = tl.load(Vertices + 2 * (first + count - 1) + 1)
        for j in range(count):
            bx = tl.load(Vertices + 2 * (first + j))
            by = tl.load(Vertices + 2 * (first + j) + 1)
            ux = bx - ax
            uy = by - ay
            vx = x - ax
            vy = y - ay
            length2 = tl.maximum(1.0e-15, ux * ux + uy * uy)
            u = tl.minimum(1.0, tl.maximum(0.0, (ux * vx + uy * vy) / length2))
            rx = vx - u * ux
            ry = vy - u * uy
            dist2 = tl.minimum(dist2, rx * rx + ry * ry)

            # Horizontal edges never straddle the ray. Avoid a speculative divide by zero.
            straddles = (ay > y) != (by > y)
            hits = straddles & (vx < ux * vy / tl.where(uy == 0.0, 1.0, uy))
            parity = parity ^ hits.to(tl.int32)
            ax = bx
            ay = by

        signed = tl.where(parity != 0, -1.0, 1.0) * tl.sqrt(dist2)
        tl.store(Output + offset + idx, signed, mask=idx < nx * ny)
