"""Use checked markers in this order only. The session's original clock stays authoritative."""
import time
from .. import master, strip
from .reduced import hybrid

def reduce_pool(p,selected,seconds):
    if p.s.stop() or p.s.left()<.13 or not p.warm:
        return
    for m,h in p.warm:
        selected.add(m)
    costs={m:p.lengths[m] for m in sorted(selected) if m in p.lengths}
    if len(costs)<=1:
        return
    start=time.monotonic()
    old=master.cost(p.warm,p.lengths)
    plan,prices=hybrid(p.target,costs,min(seconds,.4*p.s.left()),p.warm)
    p.stats['close_master_s']+=time.monotonic()-start
    p.stats['close_master_calls']+=1
    if plan and master.products(plan)==p.target and master.cost(plan,p.lengths)<old-.0001:
        p.plan_set.add(plan)
        p.refresh()
        p.stats['close_master_mm']+=max(0.,old-master.cost(p.warm,p.lengths))

def close(p):
    s=p.s
    if s.stop() or not p.warm or s.left()<.15:
        return
    start=time.monotonic()
    # Last plans may differ by complementary, low-layer columns. A smaller
    # IP can finish before the global column master exhausts its time limit.
    selected={m for _,key,_ in s.accepted if not key[2] for m,h in key[0]}
    reduce_pool(p,selected,.13)
    selected.update(p.used_columns)
    reduce_pool(p,selected,.28)
    reduce_pool(p,set(p.lengths),.40)
    ranked=sorted(p.warm,key=lambda entry: -entry[1]*p.lengths[entry[0]])
    from .tx import polish
    polish(p,ranked)
    # The primary column normally got many strip episodes already.
    # Work through the neglected columns first. Reprice again after polishing.
    for m,h in ranked[1:]+ranked[:1]:
        if s.stop() or s.left()<.44:
            break
        seconds=min(.36,s.left()-.33)
        before=p.lengths[m]
        trial=strip.compact(p.order,p.items[m],p.cols[m].poses,p.rng.getrandbits(63),seconds)
        p.stats['close_lp_calls']+=1
        if trial and p.update(m,trial):
            p.stats['close_lp_mm_at_entry']+=(before-p.lengths[m])*h
            p.refresh()
    if not s.stop():
        reduce_pool(p,selected,.17)
        reduce_pool(p,set(p.lengths),min(.65,s.left()*.4))
        p.refresh()
    p.stats['close_s']+=time.monotonic()-start

def solve_with_close(p):
    s=p.s
    # Allow exact redistribution and polishing to happen inside the original
    # budget. Do not change the production driver's own shutdown allowance.
    end=s.deadline
    allowance=min(4.5,max(0.,(s.left()-8.)*.024))
    s.deadline=end-allowance
    try:
        p.run()
    finally:
        s.deadline=end
    if allowance>=.18 and p.warm:
        close(p)
    from .reduced import totals
    for key,value in totals.items():
        p.stats['m3_'+key]=value
