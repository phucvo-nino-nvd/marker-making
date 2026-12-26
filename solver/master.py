from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

MARGINAL = 0.01
FIRST_LAYOUT = 0.02
MARKER_COST = 0.002
SPLIT_COST = 0.02
LARGE_SET_CAPS = (8, 12, 16, 24, 32)
MAX_PROBE_PIECES = 768
SECONDS_PER_EXTRA_CAP = 30
DEFAULT_DENSITY = 0.92


@dataclass
class Fabric:
    slope: float
    end_loss: float
    lo: int = 1
    hi: int = 1

    @classmethod
    def fit(cls, samples, set_length, max_useful):
        end = max(1.0, min(e for _, _, e in samples))
        slope = max(1.0, min((l - e) / i for i, l, e in samples))

        hi = max(1, min(max_useful, max(3, round(end / (MARGINAL * slope * set_length)))))
        return cls(slope, end, max(1, round(hi / 4)), hi)


def solve(order, areas, W, fabric, n_markers, max_sets, max_length=None, max_marker_plies=None, forbidden=(), nogoods=(), density=0.92, seconds=1.5, threads=16):
    from ortools.sat.python import cp_model

    S, m = range(len(order)), cp_model.CpModel()
    P = [m.new_int_var(0, max(order), f"p{k}") for k in range(n_markers)]
    R = [[m.new_int_var(0, max_sets, f"r{k}{s}") for s in S] for k in range(n_markers)]
    used = [m.new_bool_var(f"u{k}") for k in range(n_markers)]
    for k in range(n_markers):
        m.add(P[k] >= 1).only_enforce_if(used[k])
        m.add(P[k] == 0).only_enforce_if(~used[k])
        m.add(sum(R[k]) == 0).only_enforce_if(~used[k])
        m.add(sum(R[k]) >= 1).only_enforce_if(used[k])
        m.add(sum(R[k]) <= max_sets)
        if max_marker_plies:
            m.add(P[k] <= max_marker_plies)
        if max_length:
            m.add(sum(int(areas[s]) * R[k][s] for s in S) <= int(max(max_length * W * density, max(areas))))
        if k:
            m.add(P[k - 1] >= P[k])
        for g in nogoods:
            lt = []
            for s in S:
                if g[s]:
                    b = m.new_bool_var("")
                    m.add(R[k][s] < g[s]).only_enforce_if(b)
                    lt.append(b)
            m.add_bool_or(lt)
    off_main = []
    for s in S:
        prod = []
        for k in range(n_markers):
            q = m.new_int_var(0, order[s], f"q{k}{s}")
            m.add_multiplication_equality(q, [P[k], R[k][s]])
            prod.append(q)
            if k:
                off_main.append(round(areas[s] / W * fabric.slope * SPLIT_COST * 100) * q)
        m.add(sum(prod) == order[s])
    for f in forbidden:
        diff = []
        for s in S:
            b = m.new_bool_var("")
            m.add(R[0][s] != f[s]).only_enforce_if(b)
            diff.append(b)
        m.add_bool_or(diff)
    marker_cost = MARKER_COST * fabric.slope * sum(o * a for o, a in zip(order, areas)) / W
    m.minimize(round(fabric.end_loss * 100) * sum(P) + round(marker_cost * 100) * sum(used) + sum(off_main))
    sv = cp_model.CpSolver()
    sv.parameters.max_time_in_seconds, sv.parameters.num_workers = seconds, threads
    if sv.solve(m) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    plan = {}
    for k in range(n_markers):
        if sv.value(P[k]):
            r = tuple(sv.value(R[k][s]) for s in S)
            plan[r] = plan.get(r, 0) + sv.value(P[k])
    return sorted(plan.items(), key=lambda t: -t[1] * sum(t[0]))


def extra_set_caps(job, fabric, seconds):
    count = max(0, int(seconds // SECONDS_PER_EXTRA_CAP))
    total = sum(job.order)
    limit = min(total, job.max_sets or total, MAX_PROBE_PIECES // job.pcs)
    if job.max_length:
        limit = min(limit, int(job.max_length * job.W * DEFAULT_DENSITY / min(job.areas)))
    caps = {min(limit, c) for c in LARGE_SET_CAPS}
    return sorted(c for c in caps if c > fabric.hi)[:count]


def propose(order, areas, W, fabric, max_sets=None, max_length=None, n_plans=6, nogoods=(),
            density=DEFAULT_DENSITY, known=(), seconds=1.5, threads=16, extra_caps=()):
    lo, hi = fabric.lo, fabric.hi
    caps = {round(lo * (hi / lo) ** (k / max(1, n_plans - 1))) for k in range(n_plans)}
    caps.update(extra_caps)
    limit = min(sum(order), max_sets or sum(order))
    if max_length:
        limit = min(limit, max(1, int(max_length * W * density / min(areas))))
    caps = sorted({min(c, limit) for c in caps}, reverse=True)
    out, seen = [], {plan_key(p) for p in known}
    kw = dict(max_length=max_length, nogoods=nogoods, density=density, seconds=seconds)
    km = sorted({3, 4, 6, max(3, len(order))})

    def add(cap, plan):
        if plan and plan_key(plan) not in seen:
            seen.add(plan_key(plan))
            out.append((f"{'High' if cap == caps[0] else 'Compact' if cap == caps[-1] else 'Balanced'}-{cap}sets", plan))

    def job(cap):
        for k in km:
            plan = solve(order, areas, W, fabric, k, cap, threads=max(2, threads // 4), **kw)
            if plan:
                return cap, plan
        return cap, None

    with ThreadPoolExecutor(4) as ex:
        for cap, plan in ex.map(job, caps):
            add(cap, plan)
    for k in range(2 if len(out) >= 3 else 4):
        if len(out) >= n_plans or (caps[0] == 1 and out):
            break
        cap = caps[min(len(caps) - 1, 1 + k % len(caps))]
        add(cap, solve(order, areas, W, fabric, km[min(k // 2 + (max_length is not None), len(km) - 1)], cap, forbidden=[p[0][0] for _, p in out], threads=threads, **kw))
    return out


def plan_key(plan):
    return tuple(sorted(plan))


def split_spreads(plies, max_plies=None, parts=1):
    n = min(plies, max(parts, -(-plies // max_plies) if max_plies else 1))
    return [plies // n + (1 if i < plies % n else 0) for i in range(n)]


def order_mix(order, k):
    tot = sum(order)
    share = [o * k / tot for o in order]
    r = [int(x) for x in share]
    for i in sorted(range(len(order)), key=lambda i: r[i] - share[i])[:k - sum(r)]:
        r[i] += 1
    return tuple(r)


def suggest_ratios(order, fabric, max_sets=None, n=6):
    tot, out = sum(order), []
    top = min(max_sets or fabric.hi, max(fabric.hi, len(order)), tot)
    for k in sorted({max(1, round(1 + (top - 1) * i / max(1, n - 1))) for i in range(n)}):
        r = order_mix(order, k)
        if r not in out:
            out.append(r)
    return out
