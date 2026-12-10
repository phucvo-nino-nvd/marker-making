import json
import math
import os
import sys
import time

import spyrrow

from checker import check, set_area

TIME_BUDGET = 105
ATTEMPT_SECONDS = 15
SEPARATION = 1.001
CIRCLE_SIDES = 32
START_FILL = 0.8


def shape(p):
    if "radius" not in p:
        return [tuple(v) for v in p["vertices"]]
    r = p["radius"] / math.cos(math.pi / CIRCLE_SIDES)
    return [(r * math.cos(2 * math.pi * k / CIRCLE_SIDES), r * math.sin(2 * math.pi * k / CIRCLE_SIDES)) for k in range(CIRCLE_SIDES)]


def pack(inp, n, seconds, seed, initial=None):
    pieces = inp["pieces"]
    items = [spyrrow.Item(str(i), shape(p), demand=p["quantity"] * n, allowed_orientations=None) for i, p in enumerate(pieces)]
    config = spyrrow.StripPackingConfig(total_computation_time=seconds, min_items_separation=SEPARATION, seed=seed, target_width=inp["L"])
    sol = spyrrow.StripPackingInstance("", inp["W"], items).solve(config, initial_solution=initial)
    copies, placements = [0] * len(pieces), []
    for it in sol.placed_items:
        i = int(it.id)
        p = pieces[i]
        a = math.radians(it.rotation)
        c, s = math.cos(a), math.sin(a)
        tx, ty = it.translation
        pl = {"set_id": copies[i] // p["quantity"] + 1, "piece_id": p["id"]}
        copies[i] += 1
        if "radius" in p:
            pl["center"] = [round(tx, 12), round(ty, 12)]
        else:
            pl["vertices"] = [[round(tx + c * x - s * y, 12), round(ty + s * x + c * y, 12)] for x, y in p["vertices"]]
        placements.append(pl)
    return sol.width, {"placements": placements}, sol


def write(path, out):
    with open(path + ".tmp", "w") as f:
        json.dump(out, f)
    os.replace(path + ".tmp", path)


def solve(inp, path, budget=TIME_BUDGET):
    start = time.monotonic()
    write(path, {"placements": []})
    L = inp["L"]
    upper = int(L * inp["W"] // set_area(inp))
    n, best, seed, warm = max(1, int(upper * START_FILL)), 0, 0, {}
    while n <= upper and (left := budget - (time.monotonic() - start)) >= 1:
        try:
            width, out, sol = pack(inp, n, min(ATTEMPT_SECONDS, int(left)), seed, warm.get(n))
        except ValueError:
            print(f"n={n} warm rejected", file=sys.stderr)
            del warm[n]
            continue
        ok = check(inp, out)["valid"]
        print(f"n={n} width={width:.0f} ok={ok} t={time.monotonic() - start:.0f}s", file=sys.stderr)
        estimate = int(n * L / width)
        if ok:
            write(path, out)
            best, n = n, max(n + 1, estimate)
        else:
            warm[n] = min(sol, warm.get(n, sol), key=lambda s: s.width)
            n = max(best + 1, min(n - 1, estimate))
        seed += 1
    return best


if __name__ == "__main__":
    print(solve(json.load(open(sys.argv[1])), sys.argv[2]))
