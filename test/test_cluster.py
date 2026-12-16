import math

import numpy as np
import shapely as sh
from shapely.affinity import scale, translate

from cluster import SEPARATION, first_conflict, grid_search


def test_rectangle():
    vertices = [(1, 3), (11, 3), (11, 9), (1, 9)]
    result = grid_search(vertices)
    expected = 60 / ((10 + SEPARATION) * (6 + SEPARATION))
    assert math.isclose(result["grid"]["density"], expected, abs_tol=1e-6)


def test_second_row_collision():
    # Adjacent rows miss, but the second row cancels one full horizontal step.
    piece = sh.box(0, 0, 2, 10)
    assert first_conflict(piece, 10, 5, 4, lambda x, y: False) == (-1, 2)


def test_concave():
    vertices = [(0, 0), (60, 0), (60, 10), (10, 10), (10, 60), (0, 60)]
    result = grid_search(vertices)
    assert grid_search(vertices) == result
    assert result["straight"]["offset"] == 0
    assert result["straight"]["density"] < result["grid"]["density"] <= 1
    p = sh.Polygon(vertices)
    for r in result.values():
        q = translate(scale(p, -1, -1, origin="center"), *r["pair_shift"])
        patch = np.array([translate(z, i * r["dx"] + j * r["offset"], j * r["dy"])
                          for i in range(5) for j in range(5) for z in (p, q)])
        a, b = np.triu_indices(len(patch), 1)
        assert sh.distance(patch[a], patch[b]).min() >= SEPARATION - 1e-9


if __name__ == "__main__":
    test_rectangle()
    test_second_row_collision()
    test_concave()
    print("ok")
