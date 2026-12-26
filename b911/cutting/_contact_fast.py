"""Candidate only. Imports do not patch the reference checker."""
import math
import shapely
import final_checker as ch

original_too_deep = ch._too_deep


def fast_too_deep(a, b, stats):
    x, y, X, Y = a.bounds
    u, v, U, V = b.bounds
    if min(X - u, U - x, Y - v, V - y) <= ch._TOL:
        return False
    shift = 1 / 128
    guard = 32 * math.ulp(max(1, abs(x), abs(X), abs(y), abs(Y),
                             abs(u), abs(v), abs(U), abs(V)))
    if guard < shift:
        coords = shapely.get_coordinates(b)
        for delta in ((shift, 0), (-shift, 0), (0, shift), (0, -shift)):
            moved = shapely.Polygon(coords + delta)
            if moved.is_valid and a.distance(moved) > guard:
                stats["shortcut"]+=1
                return False
    return original_too_deep(a, b)
