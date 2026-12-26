"""Research-only close step after active workers have returned."""
import time

def polish(p,ranked):
    s=p.s
    if not ranked or p.order.rotation!='free' or s.left()<.60 or s.stop():
        return
    begin=time.monotonic()
    mix,h=ranked[0]
    before=p.lengths[mix]
    if any(i.lock is not None for i in p.items[mix]): return
    try:
        from .tx_lns import search
        seconds=min(1.45,.58*s.left(),s.left()-.44)
        if seconds<.12: return
        trial,meta=search(p.order,p.items[mix],p.cols[mix].poses,seconds,
                          p.rng.getrandbits(63),mode='force')
        p.stats['tx_calls']+=1
        for k,v in meta['counts'].items():
            p.stats['tx_'+k]+=v
        p.stats['tx_project_calls']+=meta['oracle']['calls']
        if not s.stop() and s.left()>.28 and p.update(mix,trial):
            p.stats['tx_layers_mm']+=(before-p.lengths[mix])*h
            p.stats['tx_after_lp_mm']+=meta['after_mm']*h
            p.refresh()
    except (ImportError,RuntimeError,ArithmeticError,ValueError,OSError) as exc:
        # Original checked incumbent remains in the planner.
        p.stats['tx_error_'+type(exc).__name__]+=1
    finally:
        p.stats['tx_wall_s']+=time.monotonic()-begin

def between(p,mix):
    """Try a pressured exchange after both lanes exit, before repricing."""
    s=p.s
    if s.stop() or s.left()<2.5 or p.order.rotation!='free': return
    h=dict(p.warm).get(mix,0)
    if not h: return
    from . import master
    before=p.lengths[mix]
    share=h*before/master.cost(p.warm,p.lengths)
    if share<.16: return
    start=time.monotonic()
    try:
        from .tx_lns import search,Cells
        if not hasattr(p,'_tx_geo'): p._tx_geo=Cells(p.order)
        budget=min(.55+.75*share,s.left()*.14)-(time.monotonic()-start)
        if budget<.15: return
        trial,meta=search(p.order,p.items[mix],p.cols[mix].poses,budget,
                          p.rng.getrandbits(63),mode='force',geometry=p._tx_geo)
        p.stats['tx_round_calls']+=1
        p.stats['tx_round_mtv']+=meta['counts'].get('pair_mtv',0)
        if s.left()>.4 and not s.stop() and p.update(mix,trial):
            p.stats['tx_round_wins']+=1
            p.stats['tx_round_mm']+=h*(before-p.lengths[mix])
            p.best_unconstrained[mix]=p.lengths[mix],trial
            p.stall[mix]=0
            p.refresh()
    except (ImportError,RuntimeError,ArithmeticError,ValueError,OSError) as exc:
        p.stats['tx_error_'+type(exc).__name__]+=1
    finally:
        p.stats['tx_round_s']+=time.monotonic()-start
