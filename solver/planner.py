import colorsys
import json
import math
import os
import time

from . import master, rows
from .model import validate
from .native import Core, Infeasible, InputError, Job, area, place, pose

PRESETS = {"fast": 25, "standard": 45, "quality": 300}
RESERVE = 2.5
ROW_BUDGET_SHARE = 0.55
ROW_ANGLE_ALERT = "Đã bỏ qua nén theo hàng để giữ góc xoay đã chọn."


def measure_fabric(core, job, limit):
    k = max(range(len(job.sizes)), key=lambda i: job.order[i] * job.areas[i])
    probes = [tuple(n * (i == k) for i in range(len(job.sizes))) for n in (1, 2, 3)]
    ms = [core.marker(r) for r in probes]
    first = core.feasible(ms, limit * master.FIRST_LAYOUT)
    ok = [m for m in ms if first[m][0]]
    total = sum(job.order)
    got = core.nest(ok, limit * 0.04) if ok else {}
    a = job.areas[k] / job.W
    avg = sum(o * x for o, x in zip(job.order, job.areas)) / total / job.W
    samples = [(a * (ms.index(m) + 1), got[m], ragged_ends([p["vertices"] for p in core.placements(m)], got[m], job.W)) for m in ok if got[m]]
    most = min(total, job.max_sets or total)
    if not samples:
        return master.Fabric(1.0, max(1.0, 3 * master.MARGINAL * avg), 1, min(3, most))
    f = master.Fabric.fit(samples, avg, most)


    n = min(3, f.hi)
    while n < f.hi:
        k = min(f.hi, math.ceil(n * 1.6))
        r = master.order_mix(job.order, k)
        m = core.marker(r)
        if not core.feasible([m], master.FIRST_LAYOUT * limit)[m][0]:
            f.hi = n
            break
        polys = [p["vertices"] for p in core.placements(m)]
        length = max(x for v in polys for x, _ in v)
        samples.append((sum(c * x for c, x in zip(r, job.areas)) / job.W, length, ragged_ends(polys, length, job.W)))
        f, n = master.Fabric.fit(samples, avg, most), k
        f.hi = max(f.hi, n)
    f.lo = max(1, round(f.hi / 4))
    return f


def ragged_ends(polys, length, W, lines=200):
    lost = 0.0
    for k in range(lines):
        y, lo, hi = (k + 0.5) * W / lines, length, 0.0
        for v in polys:
            for (x1, y1), (x2, y2) in zip(v, v[1:] + v[:1]):
                if (y1 <= y) != (y2 <= y):
                    x = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
                    lo, hi = min(lo, x), max(hi, x)
        lost += min(length, lo + length - hi)
    return lost / lines


def fit_table(core, job, left, propose, singles, plans):
    budget, ok, nogoods = left() * 0.45, {}, []
    end = left() - budget

    def probe(ratios, seconds):
        new = [r for r in dict.fromkeys(ratios) if not ok.get(r)]
        if new:
            got = core.feasible([core.marker(r) for r in new], seconds)
            for r in new:
                ok[r] = got[core.marker(r)][0]

    probe(singles, budget * 0.6)
    if not all(ok[r] for r in singles):
        probe(singles, max(1.0, left() - 1))
        if not all(ok[r] for r in singles):
            return False
    for density in (0.92, 0.86, 0.80, 0.74):
        if len(plans) >= 6 or left() < end:
            break
        cand = propose(nogoods=nogoods, density=density, known=[p for _, p in plans])
        rs = [r for _, p in cand for r, _c in p]
        probe(rs, max(0.5, min(left() - end, budget * 0.3)))
        nogoods += [r for r in dict.fromkeys(rs) if not ok[r]]
        plans += [(n, p) for n, p in cand if all(ok[r] for r, _c in p)]
    return True


def at_least_three(core, plans, max_plies):
    jobs = [(n, [(r, core.marker(r), c) for r, c in p], 1) for n, p in plans]
    base = jobs[0]
    top = max(c for _, _, c in base[1])
    parts = len(master.split_spreads(top, max_plies))
    for extra in (1, 2):
        if len(jobs) < 3 and parts + extra <= top:
            jobs.append((f"{base[0]} / {parts + extra} spreads", base[1], parts + extra))
    v = 1
    while len(jobs) < 3:
        r0, _, c0 = base[1][0]
        jobs.append((f"{base[0]} / layout {v + 1}", [(r0, core.marker(r0, v), c0)] + base[1][1:], 1))
        v += 1
    return jobs


def describe(job, name, result, elapsed, order=None, locked=()):
    result = json.loads(json.dumps(result))
    err, st = validate(job.data, result, mode=job.mode, max_plies=job.max_plies, max_sets=job.max_sets, max_length=job.max_length,
                       order=order, angle_locks=job.angle_locks, locked=locked)
    area_of = {z: sum(area(p["vertices"]) * p["quantity"] for p in job.data["pieces"] if p["size"] == z) for z in {p["size"] for p in job.data["pieces"]}}
    markers, fabric_of, cut = [], {}, {}
    for m in result["markers"]:
        k, s = m["marker_id"], st["markers"][m["marker_id"]]
        size_of = {p["set_id"]: p["size"] for p in result["placements"] if p["marker_id"] == k}
        ratio = {z: list(size_of.values()).count(z) for z in dict.fromkeys(list(job.sizes) + list(size_of.values()))}
        whole = sum(n * area_of[z] for z, n in ratio.items())
        for z, n in ratio.items():
            fabric_of[z] = fabric_of.get(z, 0) + s["length"] * s["plies"] * n * area_of[z] / whole / 1000
            cut[z] = cut.get(z, 0) + n * s["plies"]
        markers.append({"marker_id": k, "ratio": ratio, "sets": s["sets"], "plies": s["plies"], "spreads": m["spreads"],
                        "length_m": round(s["length"] / 1000, 4), "util": round(s["util"], 3)})
    units = sum(cut.values())
    return {
        "name": name, "valid": not err, "errors": err[:20], "markers": markers,
        "kpis": {
            "n_markers": len(markers), "n_spreads": sum(len(m["spreads"]) for m in markers),
            "marker_lengths_m": [m["length_m"] for m in markers], "marker_utils": [m["util"] for m in markers],
            "util": round(st["util"], 3), "fabric_m": round(st["fabric_m"], 4), "ideal_m": round(st["ideal_m"], 4),
            "m_per_unit": round(st["fabric_m"] / units, 5) if units else 0,
            "m_per_unit_by_size": {z: round(f / cut[z], 5) for z, f in fabric_of.items() if cut[z]},
            "waste_m": round(st["fabric_m"] - st["ideal_m"], 4), "runtime_min": round(elapsed / 60, 3)},
        "proposed": {"max_plies_per_spread": max(max(m["spreads"]) for m in markers), "max_sets_per_marker": max(m["sets"] for m in markers),
                     "max_table_length_mm": math.ceil(max(s["length"] for s in st["markers"].values()))},
        "clearance_mm": {"pieces": round(min(st["min_gap"], 99), 5), "edges": round(st["min_edge"], 5)},
        "result": result}


def _answer(fn, t0):
    out = {"status": "OK", "reasons": [], "alerts": [], "limits": {}, "runtime_s": 0, "plans": []}
    try:
        fn(out)
        out["plans"].sort(key=lambda p: (not p["valid"], -p["kpis"]["util"], p["kpis"]["n_spreads"]))
        if not out["plans"] or not out["plans"][0]["valid"]:
            out.update(status="FAILED", reasons=["no plan passed validation"] + (out["plans"][0]["errors"][:3] if out["plans"] else []))
    except InputError as e:
        out.update(status="INVALID_INPUT", reasons=e.reasons, plans=[])
    except Infeasible as e:
        out.update(status="INFEASIBLE", reasons=e.reasons, plans=[])
    out["runtime_s"] = round(time.time() - t0, 2)
    return out


def _budget(preset, seconds, t0):
    limit = seconds or PRESETS[preset]
    return limit, (lambda: limit - (time.time() - t0) - RESERVE)


def solve_order(data, mode="free_180", max_plies=None, max_sets=None, max_length=None, angle_locks=None,
                preset="standard", seconds=None, threads=None, seed=1, started=None, stop=None, large_sets=False,
                requested_seconds=None):

    t0 = started or time.time()
    limit, left = _budget(preset, seconds, t0)
    threads = threads or min(16, len(os.sched_getaffinity(0)))

    def go(out):
        job = Job(data, mode, max_plies, max_sets, max_length, angle_locks)
        out.update(alerts=job.alerts, limits=job.limits())
        why = job.impossible()
        if why:
            raise Infeasible(*why)
        native_limit = limit
        if large_sets and job.angle_locks:
            out["alerts"].append(ROW_ANGLE_ALERT)
        # Use the requested budget for eligibility, the remaining time for the search.
        elif large_sets and (requested_seconds or limit) >= master.SECONDS_PER_EXTRA_CAP and left() > 0:
            try:
                result, stats = rows.search(job, left() * ROW_BUDGET_SHARE, threads, seed, stop)
            except OSError as exc:
                out["alerts"].append(f"Không thể nén theo hàng. Chạy ./build-finals.sh --large-sets ({exc})")
            else:
                if result:
                    out["row_search"] = stats
                    out["plans"].append(describe(job, "Nén theo hàng", result, time.time() - t0))
            native_limit = max(0, left())
        if (stop and stop()) or (out["plans"] and left() < 1):
            return
        with Core(job, threads, seed, stop) as core:
            fabric = measure_fabric(core, job, native_limit)
            extra_caps = master.extra_set_caps(job, fabric, left()) if large_sets else ()
            out["fabric_model"] = {
                "slope": round(fabric.slope, 4),
                "end_loss_mm": round(fabric.end_loss, 1),
                "sets_range": [fabric.lo, extra_caps[-1] if extra_caps else fabric.hi],
            }

            def propose(**kw):
                return master.propose(job.order, job.areas, job.W, fabric, job.max_sets, job.max_length,
                                      seconds=min(1.5, limit * 0.02), threads=threads, extra_caps=extra_caps, **kw)
            plans = []
            if job.max_length:
                singles = [tuple(int(i == k) for i in range(len(job.sizes))) for k in range(len(job.sizes))]
                if not fit_table(core, job, left, propose, singles, plans):
                    if any(p["valid"] for p in out["plans"]):
                        return
                    raise Infeasible("no layout found for a single set of every size on this table within the time limit")
                if not plans:
                    plans.append(("Single-size markers", list(zip(singles, job.order))))
            else:
                plans = propose()
            if not plans:
                if any(p["valid"] for p in out["plans"]):
                    return
                raise Infeasible("no cutting plan found within the budget")
            jobs = at_least_three(core, plans, job.max_plies)
            core.race([[(m, c) for _, m, c in j[1]] for j in jobs], max(1.0, left()))
            placed = {m: core.placements(m) for j in jobs for _, m, _c in j[1]}
        for pname, plan, parts in jobs:
            if not all(placed[m] for _, m, _c in plan):
                continue
            big = max(range(len(plan)), key=lambda k: plan[k][2])
            res = {"markers": [], "placements": []}
            for k, (_, m, plies) in enumerate(plan):
                res["markers"].append({"marker_id": k + 1, "spreads": master.split_spreads(plies, job.max_plies, parts if k == big else 1)})
                res["placements"] += [{"marker_id": k + 1, **p} for p in placed[m]]
            out["plans"].append(describe(job, pname, res, time.time() - t0))
    return _answer(go, t0)


def solve_fixed_ratio(data, ratio=None, plies=1, mode="free_180", max_length=None, max_sets=None, angle_locks=None,
                      preset="standard", seconds=None, threads=None, seed=1, stop=None):


    t0 = time.time()
    limit, left = _budget(preset, seconds, t0)
    threads = threads or min(16, len(os.sched_getaffinity(0)))

    def go(out):
        job = Job(data, mode, None, max_sets, max_length, angle_locks, order=ratio)
        out.update(alerts=job.alerts, limits=job.limits())
        if isinstance(plies, bool) or not isinstance(plies, int) or plies < 1:
            raise InputError("plies must be a positive integer")
        if ratio and job.max_sets and sum(job.order) > job.max_sets:
            raise InputError(f"the ratio has {sum(job.order)} sets, the limit is {job.max_sets}")
        why = job.impossible()
        if ratio and job.max_length and sum(n * a for n, a in zip(job.order, job.areas)) > job.max_length * job.W:
            why.append("the ratio does not fit on the table even at 100% fill")
        if why:
            raise Infeasible(*why)
        with Core(job, threads, seed, stop) as core:
            ratios = [tuple(job.order)] if ratio else master.suggest_ratios(job.order, measure_fabric(core, job, limit), job.max_sets)
            ms = {r: core.marker(r) for r in ratios}
            if job.max_length:
                got = core.feasible(list(ms.values()), max(0.5, left() * (0.9 if ratio else 0.3)))
                ms = {r: m for r, m in ms.items() if got[m][0]}
                if not ms:
                    raise Infeasible("no layout found on this table within the time limit")
            core.race([[(m, 1)] for m in ms.values()], max(0.5, left()))
            for r, m in ms.items():
                pl = core.placements(m)
                if pl:
                    res = {"markers": [{"marker_id": 1, "spreads": [plies]}], "placements": [{"marker_id": 1, **p} for p in pl]}
                    out["plans"].append(describe(job, "Ratio " + "/".join(map(str, r)), res, time.time() - t0, order={z: n * plies for z, n in zip(job.sizes, r)}))
    return _answer(go, t0)


def repack(data, result, marker_id, locked, mode="free_180", max_plies=None, max_sets=None, max_length=None, angle_locks=None,
           preset="standard", seconds=None, threads=None, seed=1, stop=None):


    t0 = time.time()
    limit, left = _budget(preset, seconds, t0)

    def go(out):
        old = [p for p in result.get("placements", []) if p.get("marker_id") == marker_id]
        if not old or not any(m.get("marker_id") == marker_id for m in result.get("markers", [])):
            raise InputError(f"marker {marker_id} does not exist in the result")
        size_of = {}
        for p in old:
            if size_of.setdefault(p["set_id"], p["size"]) != p["size"]:
                raise InputError(f"set {p['set_id']} mixes sizes")
        ratio = {}
        for z in size_of.values():
            ratio[z] = ratio.get(z, 0) + 1
        job = Job(data, mode, max_plies, max_sets, max_length, angle_locks, order=ratio)
        out.update(alerts=job.alerts + missing(data, old), limits=job.limits())
        tpl = {(p["size"], p["id"]): i for i, p in enumerate(job.pieces)}
        bad, fixed, exact = [], {}, []
        for l in locked:
            key = (l.get("size"), l.get("piece_id"))
            tag = f"locked piece {key[0]}/{key[1]} of set {l.get('set_id')}"
            if key not in tpl or size_of.get(l.get("set_id")) != key[0]:
                bad.append(f"{tag}: no such piece on marker {marker_id}")
                continue
            t = job.pieces[tpl[key]]["vertices"]
            ps = pose(t, l["vertices"]) if "vertices" in l else (l["angle"], l["tx"], l["ty"]) if l.get("angle") in (0, 180) else None
            if ps is None:
                bad.append(f"{tag}: only moves and 0/180 degree turns are allowed")
                continue
            v = [list(map(float, q)) for q in l["vertices"]] if "vertices" in l else place(t, *ps)
            fixed.setdefault((l["set_id"], tpl[key]), []).append((ps, v))
            exact.append({"marker_id": marker_id, "set_id": l["set_id"], "size": key[0], "piece_id": key[1], "vertices": v})
            if len(fixed[l["set_id"], tpl[key]]) > job.pieces[tpl[key]]["quantity"]:
                bad.append(f"{tag}: locked more often than a set contains it")
            if mode == "all_one_way" and ps[0] == 180:
                bad.append(f"{tag}: turned by 180 degrees in mode all_one_way")
            if mode == "free_180" and not job.rots(job.pieces[tpl[key]], l["set_id"] - 1) & (2 if ps[0] == 180 else 1):
                bad.append(f"{tag}: contradicts its angle lock")

        set_angle = {}
        if mode == "per_set_one_way":
            for (sid, _), ls in fixed.items():
                for ps, _v in ls:
                    if set_angle.setdefault(sid, ps[0]) != ps[0]:
                        bad.append(f"set {sid}: locked pieces point in different directions")
        now = {}
        for p in old:
            ps = pose(job.pieces[tpl[p["size"], p["piece_id"]]]["vertices"], p["vertices"]) if (p["size"], p["piece_id"]) in tpl else None
            now.setdefault((p["set_id"], tpl.get((p["size"], p["piece_id"]))), []).append(ps)
            if ps and mode == "per_set_one_way":
                set_angle.setdefault(p["set_id"], ps[0])

        bad += lock_conflicts(exact, job.W, max_length)
        if bad:
            raise InputError(*dict.fromkeys(bad))
        items, start, order_of = [], [], []
        for sid in size_of:
            for i, p in enumerate(job.pieces):
                if p["size"] != size_of[sid]:
                    continue
                locks, spare = fixed.get((sid, i), []), list(now.get((sid, i), []))
                for ps, _v in locks:
                    if spare:
                        spare.remove(min(spare, key=lambda q: math.dist(q[1:], ps[1:]) if q else math.inf))
                for c in range(p["quantity"]):
                    rots = job.rots(p, sid - 1, set_angle.get(sid, 0))
                    if c < len(locks):
                        items.append((i, sid - 1, rots, locks[c][0]))
                        start.append(locks[c][0])
                        order_of.append(locks[c][1])
                    else:
                        items.append((i, sid - 1, rots))
                        start.append(spare.pop() if spare else None)
                        order_of.append(None)
        why = job.impossible()
        if why:
            raise Infeasible(*why)
        with Core(job, threads or min(16, len(os.sched_getaffinity(0))), seed, stop) as core:
            m = core.add("repack", items)
            known = all(start) and all(rots & (2 if s[0] == 180 else 1) for (_, _, rots, *_k), s in zip(items, start))
            if not (known and core.start_from(m, start)) and not core.feasible([m], max(0.5, left() * 0.9))[m][0]:
                raise Infeasible("no layout found around the locked pieces within the time limit")
            core.race([[(m, 1)]], max(0.5, left()))
            new = core.placements(m)
        for p, v in zip(new, order_of):
            if v:
                p["vertices"] = v
        res = {"markers": result["markers"], "placements": [p for p in result["placements"] if p["marker_id"] != marker_id] + [{"marker_id": marker_id, **p} for p in new]}
        whole = Job(data, mode, max_plies, max_sets, max_length, angle_locks)
        cut = {}
        plies = {k["marker_id"]: sum(k["spreads"]) for k in res["markers"]}
        for mid, sid, z in {(p["marker_id"], p["set_id"], p["size"]) for p in res["placements"]}:
            cut[z] = cut.get(z, 0) + plies[mid]
        single = cut != whole.order_map
        if single:
            out["alerts"].append(f"the result cuts {cut}, the order is {whole.order_map}")
        out["plans"].append(describe(whole, f"Marker {marker_id} repacked, {len(exact)} locked", res, time.time() - t0, order=cut if single else None, locked=exact))
    return _answer(go, t0)


def lock_conflicts(locked, W, max_length, tol=0.01):
    from shapely.geometry import Polygon
    bad, polys = [], []
    for l in locked:
        xs, ys = zip(*l["vertices"])
        tag = f"{l['size']}/{l['piece_id']} of set {l['set_id']}"
        if min(xs) < -tol or min(ys) < -tol or max(ys) > W + tol:
            bad.append(f"locked piece {tag} lies outside the fabric")
        if max_length and max(xs) > max_length + tol:
            bad.append(f"locked piece {tag} lies beyond the table length")
        g = Polygon(l["vertices"]).buffer(0)
        bad += [f"locked pieces {tag} and {t} overlap" for h, t in polys if g.buffer(-tol / 2).intersection(h.buffer(-tol / 2)).area > 0]
        polys.append((g, tag))
    return bad


def missing(data, placements):
    sets, out = {}, []
    for p in placements:
        s = sets.setdefault((p.get("marker_id", 1), p["set_id"]), {"size": p["size"], "n": {}})
        s["n"][p["piece_id"]] = s["n"].get(p["piece_id"], 0) + 1
    for (m, sid), s in sorted(sets.items()):
        need = {p["id"]: p["quantity"] for p in data["pieces"] if p["size"] == s["size"]}
        lack = [f"{i} ({s['n'].get(i, 0)}/{q})" for i, q in need.items() if s["n"].get(i, 0) < q]
        over = [f"{i} ({n}/{need.get(i, 0)})" for i, n in s["n"].items() if n > need.get(i, 0)]
        if lack:
            out.append(f"marker {m}, set {sid} (size {s['size']}): missing {', '.join(lack)}")
        if over:
            out.append(f"marker {m}, set {sid} (size {s['size']}): too many {', '.join(over)}")
    return out


def check(data, result, mode="free_180", max_plies=None, max_sets=None, max_length=None, angle_locks=None):
    t0 = time.time()

    def go(out):
        job = Job(data, mode, max_plies, max_sets, max_length, angle_locks)
        out.update(alerts=job.alerts + missing(job.data, result.get("placements", [])), limits=job.limits())
        if not result.get("placements") or not result.get("markers"):
            raise InputError("the result has no markers or placements")
        out["plans"].append(describe(job, "Checked result", result, time.time() - t0))
    return _answer(go, t0)


def svg(data, result, plan):
    W, gap, y0, body = data["W"], 120, 0, []
    ids = sorted({p["id"] for p in data["pieces"]})
    color = {i: "#%02x%02x%02x" % tuple(int(255 * c) for c in colorsys.hsv_to_rgb(k * 0.618 % 1, 0.45, 0.95)) for k, i in enumerate(ids)}
    width = 1000 * max(m["length_m"] for m in plan["markers"])
    for m, s in zip(result["markers"], plan["markers"]):
        k = m["marker_id"]
        y0 += gap
        body.append(f'<text x="0" y="{y0 - 25}" font-size="70">Marker {k}: {s["sets"]} sets, spreads {m["spreads"]}, L={s["length_m"]:.3f} m, {s["util"]:.2f}%</text>'
                    f'<rect x="0" y="{y0}" width="{1000 * s["length_m"]:.1f}" height="{W}" fill="#fff" stroke="#000" stroke-width="3"/>')
        for p in result["placements"]:
            if p["marker_id"] == k:
                pts = " ".join(f"{x:.1f},{y0 + W - y:.1f}" for x, y in p["vertices"])
                body.append(f'<polygon points="{pts}" fill="{color[p["piece_id"]]}" stroke="#333" stroke-width="1.5"><title>set {p["set_id"]} {p["size"]} {p["piece_id"]}</title></polygon>')
        y0 += W
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-20 0 {width + 40:.0f} {y0 + 40}" font-family="sans-serif">{"".join(body)}</svg>'


def draw(data, plan):
    return svg(data, plan["result"], plan)


def export(response, folder, name, data=None):
    os.makedirs(folder, exist_ok=True)
    path = lambda ext: os.path.join(folder, name + ext)
    for f in os.listdir(folder):
        if f in (name + ".result.json", name + ".svg") or (f.startswith(name + ".plan") and f.endswith(".json")):
            os.remove(os.path.join(folder, f))
    report = {**response, "plans": [{k: v for k, v in p.items() if k != "result"} for p in response["plans"]]}
    for i, p in enumerate(response["plans"], 1):
        report["plans"][i - 1]["file"] = f"{name}.plan{i}.json"
        for f in (path(f".plan{i}.json"),) + ((path(".result.json"),) if i == 1 and p["valid"] else ()):
            with open(f, "w", encoding="utf-8") as h:
                json.dump(p["result"], h)
    with open(path(".report.json"), "w", encoding="utf-8") as h:
        json.dump(report, h, indent=1, ensure_ascii=False)
    if data and response["plans"] and response["plans"][0]["valid"]:
        with open(path(".svg"), "w", encoding="utf-8") as h:
            h.write(draw(data, response["plans"][0]))
    return report
