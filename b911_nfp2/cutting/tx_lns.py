"""Dual-guided NFP translation search on a single in-memory Resonance marker.

The search keeps two states. Walking on an equal-length face is permitted, but
a shorter feasible incumbent is the only result ever handed to the caller.
"""
from collections import Counter
import ctypes as ct
from time import perf_counter as clock
import numpy as np

if __package__:
    from .tx_dual import Geometry
    from .tx_shift import Shifted
    from .tx_nfp import Oracle
    from .tx_soft import trade
    from .tx_force import Directional
else:
    from tx_dual import Geometry
    from tx_shift import Shifted
    from tx_nfp import Oracle
    from tx_soft import trade
    from tx_force import Directional

class Cells(Geometry):
    def planes(self,ids,x,radius,raw=False):
        rows,info=super().planes(ids,x,radius,True)
        if raw: return rows,info
        f=self.lib.dense_filter
        f.argtypes=[ct.c_int,ct.c_void_p,ct.c_void_p,ct.c_double]
        f.restype=ct.c_int
        m=f(len(rows),rows.ctypes.data,x.ctypes.data,radius)
        if not 0<=m<=len(rows): raise RuntimeError('NFP reduction')
        return rows[:m],info

def turns(ids):
    return 180*(ids%2)

def relocate(oracle,q,x,ids,score,visits,rng,length,allow_flip,mode,end,stats):
    """Destroy up to three priced pieces. Reinsert each using exact NFPs or
    abandon its change. Try an exchange with a similar box every third time.
    """
    p=x.copy()
    t=ids.copy()
    price=np.array(score) if mode!='random' else np.ones(q.n)
    priority=(.01+price)/(1+visits)**1.25*rng.uniform(.25,1.25,q.n)
    wanted=int(rng.integers(1,4))
    changed=set()
    for i in np.argsort(-priority)[:min(22,q.n)]:
        if clock()>=end or len(changed)>=wanted: break
        if q.fixed[i] or i in changed: continue
        visits[i]+=1
        w,h=q.size[i]
        a,b=length-w,q.W-h
        if min(a,b)<0: continue
        z=p[i].copy()
        step=visits[i]%4
        if step==1:
            # Exchange across grade, retaining the physical occurrence order.
            scale=np.maximum(q.size[i],1.)
            dist=np.abs((q.size-q.size[i])/scale).sum(axis=1)
            dist[(ids//2==ids[i]//2)|q.fixed]=np.inf
            for k in changed: dist[k]=np.inf
            dist+=rng.random(q.n)*.045
            j=int(np.argmin(dist))
            if dist[j]<.34:
                goal=p[j]+(q.size[j]-q.size[i])*.5
                id1=(t[i]&~1)|(t[j]&1) if allow_flip[i] else t[i]
                id2=(t[j]&~1)|(t[i]&1) if allow_flip[j] else t[j]
                lim=np.minimum(goal+32.,[a,b])
                pos=oracle.project(t,p,i,id1,goal,(*np.maximum(goal-32.,0.),*lim),ignore=j,cap=180)
                if pos is not None:
                    old=t[i]
                    p[i]=pos
                    t[i]=id1
                    goal=z+(q.size[i]-q.size[j])*.5
                    lim=np.minimum(goal+32.,[length,q.W]-q.size[j])
                    other=oracle.project(t,p,j,id2,goal,(*np.maximum(goal-32.,0.),*lim),cap=180)
                    if other is not None:
                        p[j]=other
                        t[j]=id2
                        changed.update((i,j))
                        stats['exchange']+=1
                        continue
                    t[i]=old
                    p[i]=z
        # Move to another contact region, even if the old position is legal.
        # The clipped window is part of the continuous projection problem.
        flip=allow_flip[i] and step==2
        id1=int(t[i])^int(flip)
        if step==3:
            goal=rng.uniform([0.,0.],[a,b])
            span=np.maximum(q.size[i],80.)
            lo=np.maximum(goal-span,0.)
            hi=np.minimum(goal+span,[a,b])
        else:
            span=np.maximum(q.size[i]*.36,16.)
            goal=z+span*rng.uniform(-1.,1.,2)
            lo=np.maximum(z-span,0.)
            hi=np.minimum(z+span,[a,b])
            if not flip:
                axis=int(rng.integers(2))
                d=rng.uniform(1.,min(12.,span[axis]))
                if goal[axis]<z[axis]: hi[axis]=z[axis]-d
                else: lo[axis]=z[axis]+d
        pos=oracle.project(t,p,i,id1,goal,(*lo,*hi),cap=200)
        if pos is not None and (flip or np.linalg.norm(pos-z)>1.e-6):
            p[i]=pos
            t[i]=id1
            changed.add(i)
            stats['turn' if flip else ('jump' if step==3 else 'slide')]+=1
    return p,t,changed

def search(order,items,poses,seconds,seed,mode='dual',geometry=None,rounds=60):
    """Return (poses, diagnostics). Validate with the caller's original checker."""
    start=clock()
    stop=start+seconds
    if mode not in ('lp','random','dual','walk','soft','force','raw'): raise ValueError(mode)
    if seconds<=0: return poses,dict(status='budget')
    geom=Cells(order) if geometry is None else geometry
    q=Shifted(order,items,poses,seed,geometry=geom,options={'simplex_update_limit':50})
    oracle=Oracle(geom)
    rng=np.random.default_rng(int(seed))
    visits=np.zeros(q.n,dtype=np.int32)
    allow_flip=np.asarray([order.rotation=='free' and v.angle==-1 and v.lock is None for v in items])
    x=best=q.anchor
    ids=best_ids=q.ids
    score=np.zeros(q.n)
    stats=Counter()
    hist=[]
    radius=8.
    record=base=q.origin
    stale=0
    lns=False
    last_lp=0.
    force=Directional(order,q) if mode=='force' else None
    for k in range(rounds):
        if stop-clock()<max(.001,last_lp*.4): break
        prev_x,prev_ids=x,ids
        changed=set()
        if lns:
            before=clock()
            limit=stop-max(.001,last_lp*.4)
            swap=None
            if mode in ('soft','force','raw') and stats['lns']%2==0:
                swap=trade(oracle,q,x,ids,score,visits,rng,record,allow_flip,stats,limit,clock,force,0 if mode=='raw' else 6)
            if swap is not None:
                x,ids,changed=swap
            elif mode!='walk':
                x,ids,changed=relocate(oracle,q,x,ids,score,visits,rng,record,allow_flip,
                                       mode,limit,stats)
            stats['project_s']+=clock()-before
            stats['lns']+=1
            if not changed and mode!='walk':
                stats['no_move']+=1
                if stats['no_move']>=8: break
                continue
            radius=8.
        if stop-clock()<.001: break
        t0=clock()
        q.ids=ids
        rows,_=geom.planes(ids,x,radius)
        q.trust(x,radius)
        q.update(rows)
        result,status=q.solve(stop-clock())
        last_lp=clock()-t0
        stats['lp_s']+=last_lp
        stats['solves']+=1
        if result is None:
            stats[status]+=1
            x,ids=prev_x,prev_ids
            if status in ('budget','Time limit reached'): break
            if not lns: break
            continue
        y,sol=result
        margin=geom.margin(ids,y)
        length=q.length(y)
        if margin< -5.e-7 or length>record+1.e-6:
            stats['rejected']+=1
            stats['bad_margin']+=int(margin< -5.e-7)
            x,ids=prev_x,prev_ids
            if not lns: break
            continue
        score,edges,diag=q.prices(y,sol)
        if force is not None: force.update(q,sol,ids)
        delta=record-length
        if delta>1.e-7:
            record=length
            best,best_ids=y,ids
            if lns:
                stats['lns_gain']+=delta
                if swap is not None: stats['trade_gain']+=delta
        hist.append(dict(t=clock()-start,mm=delta,nrows=len(rows),radius=radius,
                         moved=len(changed),contacts=len(edges),margin=margin))
        x=y
        stale=0 if delta>1.e-6 else stale+1
        if not lns:
            base=record
            if diag['trust_mass']>1.e-7: radius=min(40.,radius*2.)
            elif diag['artificial_mass']>1.e-7: radius=max(2.,radius*.5)
            if (stale>=2 or (stale and diag['trust_mass']+diag['artificial_mass']<=1.e-7)
                    or k>=9):
                if mode=='lp': break
                lns=True
        elif stale>=4:
            # Avoid accumulated drift in a failed neighbourhood.
            x,ids=best,best_ids
            stale=0
    q.turn=turns(best_ids)
    return q.poses(best),dict(base_mm=q.origin-base,after_mm=base-record,wall=clock()-start,
                              counts=dict(stats),oracle=oracle.stats(),history=hist)
