"""Search for shorter layouts by moving pieces between no-fit polygon cells."""

from collections import Counter
import ctypes as ct
import math
import time
from time import perf_counter as clock

import numpy as np

from .. import master
from .dean import Geometry, Shifted


class Oracle:
    def __init__(self, geometry):
        self.geom=geometry
        self.f=geometry.lib.nfp_project
        p,i=ct.c_void_p,ct.c_int
        self.f.argtypes=[p,i,p,p,i,i,i,i,p,p]
        self.f.restype=i
        self.calls=self.pops=self.opened=self.capped=self.failed=0
        self.args=np.empty(6,np.float64)
        self.out=np.empty(5,np.float64)

    def project(self, ids, xy, piece, turn_id, goal, bounds, *, ignore=-1, cap=400):
        """Return nearest feasible box-minimum, or None on failure or budget."""
        if not (ids.dtype==np.int32 and xy.dtype==np.float64 and ids.flags.c_contiguous
                and xy.flags.c_contiguous and ids.ndim==1 and xy.shape==(len(ids),2)
                and 0<=piece<len(ids) and turn_id in (ids[piece],int(ids[piece])^1)):
            raise ValueError('invalid NFP query')
        self.args[:2]=goal
        self.args[2:]=bounds
        if not np.isfinite(self.args).all(): raise ValueError('nonfinite query')
        rc=self.f(self.geom.obj,len(ids),ids.ctypes.data,xy.ctypes.data,piece,int(turn_id),
                  ignore,cap,self.args.ctypes.data,self.out.ctypes.data)
        self.calls+=1
        if rc in (-1,-3): raise RuntimeError(f'NFP geometry {rc}')
        self.pops+=int(self.out[2])
        self.opened+=int(self.out[3])
        if rc==-2: self.capped+=1
        if rc!=1:
            self.failed+=1
            return None
        if not math.isfinite(self.out[0]+self.out[1]): raise ArithmeticError('nonfinite witness')
        return self.out[:2].copy()

    def stats(self):
        return dict(calls=self.calls,pops=self.pops,cells=self.opened,capped=self.capped,failed=self.failed)

    def gls(self, ids, xy, piece, length, width, rounds=6):
        if not (ids.dtype==np.int32 and xy.dtype==np.float64 and ids.flags.c_contiguous
                and xy.flags.c_contiguous and ids.ndim==1 and xy.shape==(len(ids),2)
                and xy.flags.writeable and 0<=piece<len(ids)):
            raise ValueError('invalid GLS query')
        f=self.geom.lib.nfp_gls
        p,i,d=ct.c_void_p,ct.c_int,ct.c_double
        f.argtypes=[p,i,p,p,i,d,d,i,p]
        f.restype=i
        stats=np.zeros(4)
        status=f(self.geom.obj,len(ids),ids.ctypes.data,xy.ctypes.data,piece,length,width,
                 rounds,stats.ctypes.data)
        if status<0: raise RuntimeError('GLS geometry')
        if status==0: return None
        return stats


class Directional:
    bins=32
    def __init__(self,order,q):
        angles=np.arange(self.bins)*(2*np.pi/self.bins)
        basis=np.vstack((np.cos(angles),np.sin(angles)))
        self.h=np.array([((np.asarray(s.points)-.5*z)@basis).max(axis=0)
                         for s,z in zip(order.shapes,q.geom.size)])
        self.forces=np.zeros((q.n,self.bins))

    def update(self,q,sol,ids):
        n=q.n
        f=self.forces
        f.fill(0.)
        # When the replacement adopts its receiver's angle, both profiles
        # can be priced in the unrotated local frame.
        half=self.bins//2
        reverse=(ids%2)*half
        lam=np.asarray(sol.row_dual)
        u=np.flatnonzero((lam[n:]>1.e-8)&q.live)
        normals=q.cuts[u,2:4]
        bearing=np.rint(np.arctan2(normals[:,1],normals[:,0])*half/np.pi).astype(int)
        for k in (0,1):
            piece=q.cuts[u,k].astype(int)
            idx=(bearing+reverse[piece]+k*half)%self.bins
            np.add.at(f,(piece,idx),lam[n+u])
        rc=np.asarray(sol.col_dual)[:-1].reshape(-1,2)
        walls=(np.where(q.lower,np.maximum(rc,0),0),
               np.where(q.upper,np.maximum(-rc,0),0))
        rows=np.arange(n)
        for k,v in enumerate((lam[:n],walls[1][:,1],walls[0][:,0],walls[0][:,1])):
            f[rows,(k*(half//2)+reverse)%self.bins]+=v

    def price(self,i,ids):
        delta=self.h[ids[i]//2]-self.h[ids//2]
        gain=np.einsum('ij,ij->i',self.forces[i]-self.forces,delta)
        cost=np.max(np.abs(delta),axis=1)
        # A local linear prediction loses meaning for substantially different outlines.
        return gain/(1.+cost*.15)**1.4


def trade(oracle,q,x,ids,score,visits,rng,length,allow_flip,stats,end,clock,force=None,rounds=6):
    score=np.array(score)
    priority=(.001+score)*rng.uniform(.4,1.1,q.n)/(1.+visits)
    best=None
    # Prefer substantial pressure relief with a cheap receiving position. The
    # new pair must still repair an entire marker within the same LP budget.
    for i in np.argsort(-priority)[:20]:
        if clock()>=end: break
        if q.fixed[i] or score[i]<=0: continue
        visits[i]+=1
        change=(q.size[i]-q.size)/np.maximum(q.size[i],1.)
        shrink=change.sum(axis=1)
        relief=(score[i]-score)*shrink
        candidates=(shrink>.001)&(change.min(axis=1)>-.045)&(np.abs(change).sum(axis=1)<.25)&(~q.fixed)
        if force is not None:
            relief=force.price(i,ids)
            candidates=(relief>1.e-6)&(np.abs(change).sum(axis=1)<.26)&(~q.fixed)
            candidates&=(allow_flip[i]&allow_flip)|((ids%2)==(ids[i]%2))
            shrink=np.abs(shrink)
        if not candidates.any(): continue
        gain=np.where(candidates,relief/(.04+shrink)*rng.uniform(.25,1.,q.n),-1.)
        j=int(np.argmax(gain))
        if gain[j]<=0: continue
        t=ids.copy()
        p=x.copy()
        if allow_flip[i]: t[i]=(ids[i]&~1)|(ids[j]&1)
        if allow_flip[j]: t[j]=(ids[j]&~1)|(ids[i]&1)
        p[i]=x[j]+.5*(q.size[j]-q.size[i])
        p[j]=x[i]+.5*(q.size[i]-q.size[j])
        loss=0.
        for a in (i,j):
            report=oracle.gls(t,p,a,length,q.W,rounds)
            if report is None:
                stats['abort_mtv']+=1
                loss=float('inf')
                break
            stats['pair_mtv']+=int(report[0])
            stats['penetration_in']+=float(report[2])
            stats['penetration_out']+=float(report[3])
            loss+=report[3]
        if loss>15.: continue
        merit=relief[j]/(1.+loss)**1.5
        if best is None or merit>best[0]: best=merit,p,t,{i,j}
        if loss<.001: break
    if best is None: return None
    stats['trade']+=1
    return best[1:]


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
    geom=Geometry(order) if geometry is None else geometry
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


def polish(p,ranked):
    s=p.s
    if not ranked or p.order.rotation!='free' or s.left()<.60 or s.stop():
        return
    begin=time.monotonic()
    mix,h=ranked[0]
    before=p.lengths[mix]
    if any(i.lock is not None for i in p.items[mix]): return
    try:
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
    before=p.lengths[mix]
    share=h*before/master.cost(p.warm,p.lengths)
    if share<.16: return
    start=time.monotonic()
    try:
        if not hasattr(p,'_tx_geo'): p._tx_geo=Geometry(p.order)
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
