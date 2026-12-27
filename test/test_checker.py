import math

from solver._sheet import check

EXAMPLE = {"L": 6000, "W": 1500, "pieces": [
    {"id": "R1", "quantity": 2, "vertices": [[0, 0], [60, 0], [60, 80], [0, 80]]},
    {"id": "C1", "quantity": 1, "radius": 50}]}
TRI = {"L": 6000, "W": 1500, "pieces": [{"id": "T", "quantity": 1, "vertices": [[0, 0], [30, 0], [0, 10]]}]}
CIRCLE = {"L": 6000, "W": 1500, "pieces": [{"id": "C", "quantity": 1, "radius": 10}]}


def example_set(sid, dx):
    return [
        {"set_id": sid, "piece_id": "R1", "vertices": [[dx, 0], [dx + 60, 0], [dx + 60, 80], [dx, 80]]},
        {"set_id": sid, "piece_id": "R1", "vertices": [[dx + 180, 0], [dx + 180, 60], [dx + 100, 60], [dx + 100, 0]]},
        {"set_id": sid, "piece_id": "C1", "center": [dx + 260, 50]}]


def tri(sid, dx, mirror=False):
    v = [[0, 0], [30, 0], [0, -10]] if mirror else [[0, 0], [30, 0], [0, 10]]
    return {"set_id": sid, "piece_id": "T", "vertices": [[x + dx, y + 20] for x, y in v]}


def circle(sid, x):
    return {"set_id": sid, "piece_id": "C", "center": [x, 10]}


r = check(EXAMPLE, {"placements": example_set(1, 0) + example_set(2, 400)})
assert r["valid"] and r["n"] == 2, r
assert abs(r["WA"] - (9e6 - 2 * (2 * 4800 + math.pi * 2500))) < 0.01, r

assert check(EXAMPLE, {"placements": []}) == {"valid": True, "n": 0, "WA": 9e6, "utilization": 0.0, "errors": []}
for bad in ({}, None, [], {"placements": None}, {"placements": {}}, {"placements": "bad"}):
    r = check(EXAMPLE, bad)
    assert not r["valid"] and r["n"] == 0 and r["WA"] == 9e6 and r["errors"], r

r = check(EXAMPLE, {"placements": example_set(1, 0) + example_set(2, 230)})
assert not r["valid"] and r["n"] == 0, r

r = check(EXAMPLE, {"placements": example_set(1, 0) + example_set(2, 400)[:2]})
assert not r["valid"] and r["n"] == 0, r

assert check(TRI, {"placements": [tri(1, 0), tri(2, 31)]})["n"] == 2
assert check(TRI, {"placements": [tri(1, 0), tri(2, 30.999)]})["n"] == 0
assert check(TRI, {"placements": [tri(1, 0, mirror=True)]})["n"] == 0
assert check(TRI, {"placements": [tri(1, -0.001)]})["n"] == 0
assert check(TRI, {"placements": [{**tri(1, 0), "set_id": "1"}]})["n"] == 0
assert check(TRI, {"placements": [{**tri(1, 0), "set_id": -1}]})["n"] == 0
assert check(TRI, {"placements": [{**tri(1, 0), "set_id": 0}]})["n"] == 1

assert check(CIRCLE, {"placements": [circle(1, 10), circle(2, 31)]})["n"] == 2
assert check(CIRCLE, {"placements": [circle(1, 10), circle(2, 30.99)]})["n"] == 0
print("ok")
