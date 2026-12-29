"""Try a one- or two-size mix for a repeated row layout.

This file deliberately imports neither research data nor benchmark results.
The production planner owns all acceptance and time checks.
"""
from itertools import combinations


def row_mix(order, rng, visit, active=(), prices=None):
    """Propose a small or medium mix; respect the order and hard limits."""
    eligible = [i for i, count in enumerate(order.demand) if count >= 1 and order.areas[i] > 0]
    if not eligible or order.max_sets < 2:
        return None
    groups = [(i,) for i in eligible] + list(combinations(eligible, 2))
    if visit < len(groups):
        group = groups[visit]
    elif active and rng.random() < .28:
        # New row alignment for a known useful marker.
        live = [(mix, height) for mix, height in active
                if 2 <= sum(mix) <= 22 and sum(n > 0 for n in mix) <= 2]
        if live:
            weights = [order.ideal(mix)*height for mix, height in live]
            return rng.choices([m for m, _ in live], weights)[0]
        group = rng.choice(groups)
    elif prices and rng.random() < .55:
        potential = [max(.01*area/order.width, price-area/order.width)
                     for area, price in zip(order.areas, prices)]
        group = rng.choices(groups, [sum(order.demand[i]*potential[i] for i in g)/len(g)
                                     for g in groups])[0]
    else:
        group = rng.choice(groups)
    amount = sum(order.demand[i] for i in group)
    high = int(min(order.max_sets, amount, 22))
    candidates = []
    for total in range(2, high+1):
        counts = [0]*4
        if len(group) == 1:
            counts[group[0]] = total
        else:
            first, second = group
            x = round(total*order.demand[first]/amount)
            if rng.random() < .30:
                x = rng.randint(1,total-1)
            counts[first] = max(1, min(total-1, x))
            counts[second] = total-counts[first]
        mix = tuple(counts)
        if not order.fits_bounds(mix) or any(x>d for x,d in zip(mix,order.demand)):
            continue
        n = sum(x*n for x,n in zip(mix,order.counts))
        if not 4 <= n <= 600:
            continue
        height = min(order.demand[i]//counts[i] for i in group)
        residue = sum(order.demand[i]-counts[i]*height for i in group)
        rank = residue/amount + .005*abs(total-14) + rng.uniform(0.,.20)
        if total < 6:
            rank += .18
        candidates.append((rank,mix))
    if candidates:
        candidates.sort()
        return rng.choice(candidates[:4])[1]
    return None


def offer_rows(planner, search, visit):
    """Call between geometry batches, after the three early alternatives."""
    s = planner.s
    if (not search.workers or len(s.accepted)<3 or s.left()<.45 or s.stop()
            or s.initial is not None or planner.order.max_sets<2):
        return False
    mix = row_mix(planner.order, planner.rng, visit, planner.warm, planner.prices)
    if mix is None:
        return False
    if mix not in planner.items:
        planner.items[mix]=planner.order.items(mix)
    items=planner.items[mix]
    if not (4<=len(items)<=600):
        return False
    planner.stats["row_calls"]+=1
    worker = search.workers[0]
    style = 17 if worker.b911 and planner.order.rotation == "free" and visit % 5 in (1, 3) else 16
    poses=worker.search(items,planner.rng.getrandbits(63),style,64,min(.4,s.left()))
    if poses is None:
        planner.stats["row_empty"]+=1
        return False
    if planner.update(mix,poses):
        planner.stats["row_accepted"]+=1
        planner.best_unconstrained[mix]=planner.lengths[mix],poses
        planner.stall[mix]=0
        planner.refresh()
        return True
    return False
