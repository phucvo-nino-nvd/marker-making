"""Physics-preserving contact clearance for newly generated columns only.
Never bypass exact checking or relax the table cap. No warm file imports.
"""
from time import perf_counter
import math

def spaced(p,mix,poses):
    s=p.s
    if (s.initial or s.constraints or p.order.rotation!='free' or len(s.accepted)<3
            or s.left()<.45 or s.stop() or not 6<=len(poses)<=640):
        return False
    items=p.items[mix]
    if len(items)!=len(poses) or any(it.lock is not None for it in items):return False
    def length(q):
        return max(x+p.order.shapes[it.shape].width for it,(x,y,a) in zip(items,q))
    before=length(poses)
    limit=min(p.order.max_length,p.lengths.get(mix,math.inf)-1.e-7)
    if before>limit or not math.isfinite(before):return False
    start=perf_counter()
    try:
        from .dean_positive import clear
        alt,meta=clear(p.order,items,poses,seconds=.03,mode='soft',cap=before)
    except (ValueError,RuntimeError,ArithmeticError) as e:
        p.stats['gap_error']+=1
        return False
    finally:
        p.stats['gap_s']+=perf_counter()-start
        p.stats['gap_calls']+=1
    if alt is poses or not meta.get('opened'):return False
    if not (length(alt)<=min(before,limit)):return False
    if p.update(mix,alt):
        p.stats['gap_ok']+=1
        return True
    p.stats['gap_fallback']+=1
    return False
