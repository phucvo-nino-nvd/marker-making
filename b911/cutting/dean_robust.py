"""Guarded sparse compaction. Preserve all rows at degenerate contacts."""
from functools import lru_cache
from pathlib import Path
import ctypes as ct

from .dean_dual import Geometry, clock, F, I, np
from .dean_refined import Shifted

@lru_cache(maxsize=1)
def _filter():
    f=ct.CDLL(str(Path(__file__).resolve().parents[1]/'solver/target/release/libguard.so')).dense_filter
    f.argtypes=[ct.c_int,ct.c_void_p,ct.c_void_p,ct.c_double]
    f.restype=ct.c_int
    return f

class Guarded(Geometry):
    def planes(self,ids,x,radius,raw=False):
        rows,info=super().planes(ids,x,radius,True)
        if raw: return rows,info
        m=_filter()(len(rows),rows.ctypes.data,x.ctypes.data,radius)
        if not 0<=m<=len(rows): raise RuntimeError('NFP redundancy')
        info[3]=m
        return rows[:m],info

@lru_cache(maxsize=1)
def workspace(order):
    return Guarded(order)

def analyze(order,items,xy,seconds,seed):
    return compact(order,items,xy,seconds,seed)

def compact(order,items,xy,seconds,seed,*,radius=8.,rounds=10,geometry=None,options=None,
            max_radius=48.,cool=True):
    """Simultaneous LP with refresh of all CFSR choices and incremental simplex."""
    start=clock()
    deadline=start+max(float(seconds),0.)
    geom=workspace(order) if geometry is None else geometry
    opts={'simplex_update_limit':50}
    if options: opts.update(options)
    q=Shifted(order,items,xy,seed,geometry=geom,options=opts)
    x=best=q.anchor
    record=q.origin
    status='budget'
    scores=[0.]*q.n
    edges=[]
    bound=None
    history=[]
    init=clock()-start
    movement=radius
    rejected=None
    for iteration in range(rounds):
        if deadline-clock()<.0008:
            status='budget'
            break
        begin=clock()
        rows,counters=q.geom.planes(q.ids,x,movement)
        planes_end=clock()
        q.trust(x,movement)
        add,change=q.update(rows)
        pre=clock()
        answer,status=q.solve(deadline-pre)
        post=clock()
        if answer is None: break
        trial,sol=answer
        margin=q.geom.margin(q.ids,trial)
        length=q.length(trial)
        if margin < -5.e-7 or length>record+1.e-5:
            status='failed separation' if margin < -5.e-7 else 'infeasible incumbent'
            rejected=dict(margin=margin,length=length,round=iteration)
            break
        bound=q.origin+float(sol.col_value[-1])
        scores,edges,diag=q.prices(trial,sol)
        change_mm=record-length
        if length<record:
            best=trial
            record=length
        history.append(dict(d=movement,nrows=len(rows),nnear=int(counters[0]),
                           ncells=int(counters[1]),nraw=int(counters[2]),ncache=int(counters[4]),
                           nadd=add,nflip=change,nstored=len(q.live),
                           before_mm=float(counters[5]),margin=margin,length=length,
                           steps=int(q.lp.getInfo().simplex_iteration_count),
                           planes_s=planes_end-begin,build_s=pre-planes_end,
                           solve_s=post-pre,round_s=clock()-begin,**diag))
        x=trial
        if diag['trust_mass']>1.e-7:
            movement=min(max_radius,movement*2.)
        elif diag['artificial_mass']>1.e-7:
            if cool: movement=max(2.,min(movement*.5,radius))
        elif change_mm<=1.e-6:
            status='local'
            break
        if iteration>1 and change_mm<=1.e-7 and history[-2]['length']<=length+1.e-7:
            status='degenerate'
            break
    result=dict(xy=q.poses(best),scores=scores,edges=edges,length=record,bound=bound,
                meta=dict(method='cdt_cfsr_v2',status=status,setup_s=init,rejected=rejected,
                          history=history))
    result['wall_s']=clock()-start
    return result

