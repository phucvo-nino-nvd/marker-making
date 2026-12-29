"""Local simultaneous compaction and geometric shadow prices.

Coordinates are original box minima in millimetres. Each price is normalized per
millimetre of relaxation along a unit-normal row. Bound is the last *restricted*
LP optimum, never a lower bound for the unconstrained packing problem.
"""
import ctypes as ct
from functools import lru_cache
from time import perf_counter as clock
from types import SimpleNamespace

import highspy as hs
import numpy as np
import shapely

from ..native import B911_DIR

INF=hs.kHighsInf
F=np.float64
I=np.int32

@lru_cache(maxsize=1)
def _engine():
    lib=ct.CDLL(str(B911_DIR / "libtxnfp.so"))
    p,i,d=ct.c_void_p,ct.c_int,ct.c_double
    for name,ret,args in [
        ('create',p,[]),('free',None,[p]),('add',i,[p,d,d,i,p]),
        ('planes',i,[p,i,p,p,d,i,p,p]),('margin',d,[p,i,p,p]),
        ('active',i,[p,p,p,i,p,p])]:
        f=getattr(lib,'geom_'+name)
        f.restype=ret
        f.argtypes=args
    lib.dense_filter.argtypes=[i,p,p,d]
    lib.dense_filter.restype=i
    return lib

class Geometry:
    """Reusable only across markers of the same in-memory order."""
    def __init__(self,order):
        self.lib=_engine()
        self.obj=self.lib.geom_create()
        if not self.obj:
            raise MemoryError('NFP catalogue')
        self.size=np.asarray([(s.width,s.height) for s in order.shapes],F)
        # CDT retains original vertices. Verify coverage before convex merging.
        polygons=np.array([shapely.Polygon(s.points) for s in order.shapes])
        if not shapely.is_valid(polygons).all():
            raise ValueError('invalid polygon')
        split=shapely.constrained_delaunay_triangles(polygons)
        triangles,owner=shapely.get_parts(split,return_index=True)
        counts=np.bincount(owner,minlength=len(polygons))
        if (np.any(counts==0) or not np.allclose(shapely.area(split),shapely.area(polygons),rtol=1.e-12,atol=1.e-9)):
            raise ValueError('CDT coverage')
        vertices=shapely.get_coordinates(triangles).reshape(-1,4,2)
        vertices=np.ascontiguousarray(vertices[:,:3,:],F)
        self.parts=[]
        for (w,h),m,u in zip(self.size,counts,np.cumsum(counts)-counts):
            k=self.lib.geom_add(self.obj,w,h,int(m),vertices[u:].ctypes.data)
            if k<1: raise ValueError('decomposition')
            self.parts.append(k)

    def __del__(self):
        if getattr(self,'obj',None):
            self.lib.geom_free(self.obj)
            self.obj=None

    def planes(self,ids,x,radius):
        ptr=ct.POINTER(ct.c_double)()
        stats=np.empty(9,F)
        n=self.lib.geom_planes(self.obj,len(ids),ids.ctypes.data,x.ctypes.data,
                                radius,1,ct.byref(ptr),stats.ctypes.data)
        if n<0: raise RuntimeError("NFP extraction")
        rows=np.ctypeslib.as_array(ptr,shape=(n,7)).copy() if n else np.empty((0,7),F)
        m=self.lib.dense_filter(n,rows.ctypes.data,x.ctypes.data,radius)
        if not 0<=m<=n: raise RuntimeError("NFP reduction")
        stats[3]=m
        return rows[:m],stats

    def margin(self,ids,x):
        return self.lib.geom_margin(self.obj,len(ids),ids.ctypes.data,x.ctypes.data)

    def slack(self,ids,x,active):
        gap=np.empty(len(active),F)
        k=self.lib.geom_active(self.obj,ids.ctypes.data,x.ctypes.data,
                               len(active),active.ctypes.data,gap.ctypes.data)
        if k: raise RuntimeError('NFP active cells')
        return gap

# An individual operator runs on a single CPU. A large cache here would retain
# order data across unrelated jobs. The solver state itself is never cached.
@lru_cache(maxsize=1)
def workspace(order):
    return Geometry(order)


def _must(status):
    if status==hs.HighsStatus.kError:
        raise RuntimeError("HiGHS error")

class LocalLP:
    def __init__(self,order,items,xy,seed=0,*,geometry=None):
        self.geom=workspace(order) if geometry is None else geometry
        self.W=float(order.width)
        self.n=len(items)
        n=self.n
        pose=np.asarray(xy,F)
        if not n or pose.shape!=(n,3) or not np.all(np.isfinite(pose)):
            raise ValueError("invalid pose")
        if any(z[2] not in (0,180) or item.angle not in (-1,z[2])
               or (item.lock is not None and tuple(z)!=tuple(item.lock))
               for z,item in zip(pose,items)):
            raise ValueError("angle or lock")
        self.turn=pose[:,2].astype(I)
        self.ids=2*np.asarray([i.shape for i in items],I)+(self.turn//180)
        if self.ids.min()<0 or self.ids.max()>=2*len(self.geom.parts):
            raise ValueError('unknown shape')
        self.size=self.geom.size[self.ids//2]
        self.anchor=np.ascontiguousarray(pose[:,:2])
        self.fixed=np.asarray([i.lock is not None for i in items])
        self.col=np.arange(2*n,dtype=I)
        self.lp=hs.Highs()
        h=self.lp
        for k,v in [('output_flag',False),('solver','simplex'),('presolve','off'),
                    ('threads',1),('parallel','off'),('random_seed',int(seed)%2147483647),
                    ('small_matrix_value',1.e-12),('primal_feasibility_tolerance',1.e-9),
                    ('dual_feasibility_tolerance',1.e-9)]:
            _must(h.setOptionValue(k,v))
        lo=np.full(2*n+1,-INF); lo[-1]=0.
        _must(h.addVars(2*n+1,lo,np.full(2*n+1,INF)))
        _must(h.changeColCost(2*n,1.))
        # Keep wall rows separate from trust-region column bounds.
        idx=np.r_[self.col[::2],self.col[1::2],self.col[1::2],
                  np.column_stack((self.col[::2],np.full(n,2*n,I))).ravel()]
        val=np.r_[np.ones(2*n),-np.ones(n),np.tile([-1.,1.],n)]
        start=np.r_[np.arange(3*n,dtype=I),np.arange(3*n,5*n,2,dtype=I)]
        self.wall=np.r_[np.zeros(2*n),self.size[:,1]-self.W,self.size[:,0]]
        _must(h.addRows(4*n,self.wall,np.full(4*n,INF),len(idx),start,idx,val))
        self.cuts=np.empty((0,7),F)
        self.live=np.zeros(0,bool)
        self.index={}

    def length(self,x):
        return float(np.max(x[:,0]+self.size[:,0]))

    def poses(self,x):
        return [(float(z[0]),float(z[1]),int(turn)) for z,turn in zip(x,self.turn)]

    def _append(self,rows):
        m=len(rows)
        if not m: return
        a=rows[:,0].astype(I)*2
        b=rows[:,1].astype(I)*2
        idx=np.column_stack((a,a+1,b,b+1)).ravel()
        coef=rows[:,2:4]
        val=np.column_stack((-coef,coef)).ravel()
        # Omit zeros and negligible normals to keep the sparse basis clean.
        mask=np.abs(val)>1.e-12
        start=np.cumsum(np.r_[0,mask.reshape(m,4).sum(axis=1)[:-1]],dtype=I)
        _must(self.lp.addRows(m,np.ascontiguousarray(rows[:,4]),np.full(m,INF),int(mask.sum()),
                              start,idx[mask],val[mask]))
        self.cuts=np.vstack((self.cuts,rows))
        self.live=np.r_[self.live,np.ones(m,bool)]

    def prices(self,x,sol):
        n=self.n
        lam=np.maximum(0.,np.asarray(sol.row_dual,F))
        walls=lam[:4*n].reshape(4,n)
        masses=lam[4*n:]*self.live
        active=masses>1.e-8
        rows=self.cuts[active]
        values=masses[active]
        gaps=self.geom.slack(self.ids,x,rows)
        artificial=gaps>1.e-6
        score=walls.sum(axis=0)
        edges=[]
        if len(rows):
            pair=rows[:,:2].astype(I)
            code=pair[:,0]*n+pair[:,1]
            idx,labels=np.unique(code,return_inverse=True)
            price=np.bincount(labels,weights=values)
            i,j=idx//n,idx%n
            np.add.at(score,i,price)
            np.add.at(score,j,price)
            edges=[[int(a),int(b),float(c)] for a,b,c in zip(i,j,price)]
        rc=np.abs(np.asarray(sol.col_dual,F)[:-1].reshape(n,2))
        return score.tolist(),edges,dict(artificial_count=int(artificial.sum()),
                         artificial_mass=float(values[artificial].sum()),
                         pair_mass=float(values.sum()),wall_mass=walls.sum(1).tolist(),
                         trust_mass=float(rc[~self.fixed].sum()),
                         lock_mass=float(rc[self.fixed].sum()))


class Shifted(LocalLP):
    # Relative movement variables about a fixed reference avoid cancellation.
    def __init__(self,order,items,xy,seed=0,*,geometry=None,options=None):
        super().__init__(order,items,xy,seed,geometry=geometry)
        n=self.n
        h=self.lp
        if options:
            for name,value in options.items():
                _must(h.setOptionValue(name,value))
        _must(h.deleteRows(3*n,np.arange(3*n,dtype=I)))
        self.offset=n
        self.origin=self.length(self.anchor)
        self.right=self.anchor[:,0]+self.size[:,0]-self.origin
        _must(h.changeRowsBounds(n,np.arange(n,dtype=I),self.right,np.full(n,INF)))
        _must(h.changeColBounds(2*n,-self.origin,INF))
        self.floor=-self.anchor
        self.ceil=np.column_stack((np.full(n,INF),self.W-self.size[:,1]-self.anchor[:,1]))

    def trust(self,x,radius):
        where=x-self.anchor
        if self.fixed.any():
            delta=np.where(self.fixed,0.,radius)[:,None]
        else:
            delta=radius
        lo=where-delta
        hi=where+delta
        self.lower=lo<self.floor+1.e-9
        self.upper=hi>self.ceil-1.e-9
        _must(self.lp.changeColsBounds(2*self.n,self.col,np.maximum(lo,self.floor).ravel(),
                                       np.minimum(hi,self.ceil).ravel()))

    def shift(self,rows):
        shifted=rows.copy()
        d=self.anchor[rows[:,1].astype(I)]-self.anchor[rows[:,0].astype(I)]
        shifted[:,4]-=np.einsum('ij,ij->i',rows[:,2:4],d)
        return shifted

    def update(self,rows):
        keys=rows.view('V56').ravel().tolist()
        old=len(self.live)
        live=np.zeros(old,bool)
        fresh=[]
        seen=self.index
        for k,key in enumerate(keys):
            j=seen.get(key)
            if j is None:
                seen[key]=old+len(fresh)
                fresh.append(k)
            elif j<old:
                live[j]=True
        diff=np.flatnonzero(live!=self.live)
        if len(diff):
            lb=np.where(live[diff],self.cuts[diff,4],-INF)
            _must(self.lp.changeRowsBounds(len(diff),(self.offset+diff).astype(I),lb,np.full(len(diff),INF)))
            self.live=live
        self._append(self.shift(rows[fresh]))
        return len(fresh),len(diff)

    def solve(self,left):
        if left<=0.00025: return None,"budget"
        h=self.lp
        _must(h.setOptionValue("time_limit",float(h.getRunTime()+left)))
        h.run()
        code=h.getModelStatus()
        if code!=hs.HighsModelStatus.kOptimal:
            return None,h.modelStatusToString(code)
        sol=h.getSolution()
        if not sol.value_valid or not sol.dual_valid: return None,"invalid solution"
        x=self.anchor+np.asarray(sol.col_value,F)[:-1].reshape(-1,2)
        x[:,0]=np.maximum(x[:,0],0.)
        x[:,1]=np.clip(x[:,1],0.,self.W-self.size[:,1])
        x[self.fixed]=self.anchor[self.fixed]
        return (x,sol),"optimal"

    def prices(self,x,sol):
        rc=np.asarray(sol.col_dual,F)[:-1].reshape(-1,2)
        on_wall=((rc>0.)&self.lower | (rc<0.)&self.upper)&(~self.fixed[:,None])
        wall=np.where(on_wall,rc,0.)
        p=SimpleNamespace(col_dual=np.r_[np.where(on_wall,0.,rc).ravel(),0.],
                          row_dual=np.r_[wall[:,0],np.maximum(0.,wall[:,1]),
                                         np.maximum(0.,-wall[:,1]),sol.row_dual])
        return super().prices(x,p)


class Narrow(Shifted):
    def __init__(self,order,items,xy,seed,*,reach,geometry,options):
        super().__init__(order,items,xy,seed,geometry=geometry,options=options)
        # If a pose can move no more than H in either x direction through
        # the entire call, any piece ending 2H behind L0 cannot set the new L.
        self.ends=np.flatnonzero(self.right>=-2*reach-1.e-7)
        mask=np.ones(self.n,bool)
        mask[self.ends]=False
        drop=np.flatnonzero(mask).astype(I)
        if len(drop):
            _must(self.lp.deleteRows(len(drop),drop))
        self.offset=len(self.ends)
        self.reach=reach
        self.fraction=(self.anchor[:,0]+self.size[:,0]*.5)/self.origin

    def trust(self,x,radius,pull=0.):
        where=x-self.anchor
        lo=where-radius
        hi=where+radius
        lo[:,0]-=pull*self.fraction
        lo=np.maximum(lo,-self.reach)
        hi=np.minimum(hi, self.reach)
        lo[self.fixed]=hi[self.fixed]=0.
        self.lower=lo<self.floor+1.e-9
        self.upper=hi>self.ceil-1.e-9
        lb=np.maximum(lo,self.floor)
        ub=np.minimum(hi,self.ceil)
        self.left=x-(lb+self.anchor)
        self.rightward=ub+self.anchor-x
        _must(self.lp.changeColsBounds(2*self.n,self.col,lb.ravel(),ub.ravel()))

    def filter(self,x,rows):
        if not len(rows):return rows
        a=rows[:,0].astype(I)
        b=rows[:,1].astype(I)
        normals=rows[:,2:4]
        rel=x[b]-x[a]
        # n·t >= rhs is automatic if the worst possible t still satisfies it.
        low=rel-self.left[b]-self.rightward[a]
        high=rel+self.rightward[b]+self.left[a]
        worst=(np.where(normals>0.,low,high)*normals).sum(axis=1)
        return rows[worst<rows[:,4]+1.e-9]

    def prices(self,x,sol):
        right=np.zeros(self.n)
        right[self.ends]=sol.row_dual[:self.offset]
        y=SimpleNamespace(col_dual=sol.col_dual,row_dual=np.r_[right,sol.row_dual[self.offset:]])
        return super().prices(x,y)


def clear(order,items,xy,*,gap=1.e-7,units=150.,mode='soft',seconds=.07,geometry=None,cap=None):
    """Open tight contacts before the independent geometry check."""
    start=clock()
    q=workspace(order) if geometry is None else geometry
    pose=np.asarray(xy,np.float64)
    ids=2*np.asarray([it.shape for it in items],I)+(pose[:,2]==180.)
    fixed=np.asarray([it.lock is not None for it in items],bool)
    size=q.size[ids//2]
    x=np.ascontiguousarray(pose[:,:2])
    n=len(items)
    rows,stats=q.planes(ids,x,(units+1)*gap)
    a,b=rows[:,:2].astype(I).T
    normal=rows[:,2:4]
    gap0=(np.einsum('ij,ij->i',normal,x[b]-x[a])-rows[:,4])/gap
    m=len(rows)
    if not m:return xy,dict(status='none')
    soft=mode=='soft'
    k=2*n+(m if soft else 0)
    h=hs.Highs()
    for name,value in [('output_flag',False),('parallel','off'),('threads',1),('presolve','off'),
                       ('solver','simplex'),('simplex_dual_edge_weight_strategy',1),
                       ('simplex_scale_strategy',0),('simplex_update_limit',150),
                       ('primal_feasibility_tolerance',1.e-7)]:
        _must(h.setOptionValue(name,value))
    lower=np.maximum(-x/gap,-units)
    upper=np.full((n,2),units)
    upper[:,1]=np.minimum(upper[:,1],(order.width-size[:,1]-x[:,1])/gap)
    if cap is not None:
        upper[:,0]=np.minimum(upper[:,0],(cap-(x[:,0]+size[:,0]))/gap)
    lower[fixed]=upper[fixed]=0.
    if soft:
        _must(h.addVars(k,np.r_[lower.ravel(),np.zeros(m)],np.r_[upper.ravel(),np.ones(m)]))
        _must(h.changeColsCost(m,np.arange(2*n,k,dtype=I),-np.ones(m)))
        idx=np.column_stack((2*a,2*a+1,2*b,2*b+1,np.arange(2*n,k,dtype=I)))
        val=np.column_stack((-normal,normal,-np.ones(m)))
        lb=-gap0
    else:
        _must(h.addVars(k,lower.ravel(),upper.ravel()))
        idx=np.column_stack((2*a,2*a+1,2*b,2*b+1))
        val=np.column_stack((-normal,normal))
        supplement=np.ones(m)
        if mode=='paired':
            same=np.r_[False,(a[1:]==a[:-1])&(b[1:]==b[:-1])]
            multiple=same|np.r_[same[1:],False]
            supplement[multiple]=0.
        lb=supplement-gap0
    mask=np.abs(val)>1.e-12
    offset=np.cumsum(np.r_[0,mask.sum(1)[:-1]],dtype=I)
    _must(h.addRows(m,lb,np.full(m,INF),int(mask.sum()),offset,idx[mask],val[mask]))
    _must(h.setOptionValue('time_limit',max(.0001,seconds-clock()+start)))
    h.run()
    status=h.getModelStatus()
    report=dict(status=h.modelStatusToString(status),m=m,steps=h.getInfo().simplex_iteration_count)
    if status!=hs.HighsModelStatus.kOptimal:return xy,report
    v=np.asarray(h.getSolution().col_value,F)
    y=x+gap*v[:2*n].reshape(n,2)
    y[:,0]=np.maximum(y[:,0],0.)
    y[:,1]=np.clip(y[:,1],0.,order.width-size[:,1])
    y[fixed]=x[fixed]
    margin=q.margin(ids,y)
    report.update(margin=margin,opened=int(np.sum(v[2*n:]>.5)) if soft else int(supplement.sum()))
    if margin< -1.e-8:return xy,dict(**report,rejected=True)
    return [(float(p[0]),float(p[1]),int(z[2])) for p,z in zip(y,xy)],report


def compact(order,items,xy,seconds,seed,*,rounds=5,radius=None,pull=None,
            mode='adaptive',open_contacts=True,geometry=None,options=None):
    start=clock()
    deadline=start+seconds
    n=len(items)
    if (not n or len(xy)!=n or not np.isfinite(seconds) or
        mode not in ('adaptive','wide','tight','quick')):
        raise ValueError('invalid LP request')
    unit=float(order.width)/1500.
    if radius is None: radius={'adaptive':16.,'wide':21.,'tight':8.,'quick':5.}[mode]*unit
    if pull is None: pull={'adaptive':12.,'wide':0.,'tight':0.,'quick':12.}[mode]*unit
    scale=max(float(radius),1.e-3)
    thrust=max(float(pull),0.)
    cap=max(32.*unit,scale)
    thrust_cap=max(45.*unit,thrust)
    cfg=dict(simplex_update_limit=150,simplex_dual_edge_weight_strategy=1,simplex_scale_strategy=0)
    if options:cfg.update(options)
    geom=workspace(order) if geometry is None else geometry
    # Total movement bound is verified by every call to trust(), including
    # when the direction-specific box changes size after a pressure signal.
    max_shift=(cap+thrust_cap)*max(1,rounds)
    q=Narrow(order,items,xy,seed,reach=max_shift,geometry=geom,options=cfg)
    setup=clock()-start
    exit_guard=min(.16*max(seconds,0.),.001+.000040*n)
    clear_guard=min(.17*max(seconds,0.),.002+.000038*n) if open_contacts else 0.
    anchor=best=q.anchor
    record=q.origin
    scores=[0.]*n
    edges=[]
    bound=None
    status='budget'
    rejected=None
    opening=None
    history=[]
    for step in range(rounds):
        t=clock()
        reserve=exit_guard+(clear_guard if step else 0.)
        if deadline-t<reserve+.0005:
            status='budget'
            break
        q.trust(anchor,scale,thrust)
        rows,raw=q.geom.planes(q.ids,anchor,scale+thrust*.5)
        rows=q.filter(anchor,rows)
        after_planes=clock()
        adds,changes=q.update(rows)
        after_setup=clock()
        answer,status=q.solve(deadline-after_setup-reserve)
        after_solve=clock()
        if answer is None:break
        trial,sol=answer
        margin=q.geom.margin(q.ids,trial)
        length=q.length(trial)
        estimated=q.origin+float(sol.col_value[-1])
        if (not np.isfinite(length+margin+estimated) or margin< -5.e-7 or
                abs(length-estimated)>1.e-5 or length>record+1.e-6):
            status='numerical'
            rejected=dict(margin=margin,length=length,estimate=estimated)
            break
        scores,edges,diag=q.prices(trial,sol)
        bound=estimated
        gain=record-length
        if gain>0.:
            best=trial
            record=length
        anchor=trial
        history.append(dict(d=scale,pull=thrust,nrows=len(rows),nraw=int(raw[2]),
                            ends=q.offset,nadd=adds,nchange=changes,length=record,margin=margin,
                            steps=q.lp.getInfo().simplex_iteration_count,
                            planes_s=after_planes-t,build_s=after_setup-after_planes,
                            solve_s=after_solve-after_setup,round_s=clock()-t,**diag))
        if diag['trust_mass']<1.e-7 and diag['artificial_mass']<1.e-7 and gain<1.e-6:
            status='local'
            break
        if step>1 and history[-3]['length']<record+1.e-6:
            status='degenerate'
            break
        if mode=='adaptive':
            pressure=diag['trust_mass']
            if pressure>.18 or gain>.65*(scale+thrust):
                scale=min(cap,1.25*scale)
                thrust=min(thrust_cap,max(8.*unit,1.45*thrust))
            elif pressure>.03:
                scale=min(cap,max(8.*unit,scale*.85))
                thrust=max(5.*unit,thrust*.78)
            else:
                scale=max(4.*unit,scale*.62)
                thrust=max(2.*unit,thrust*.4)
        elif mode=='quick':
            scale=min(cap,scale*1.4)
        elif mode=='wide':
            scale=min(cap,scale*1.25)
        else:
            scale=min(cap,scale*1.6)
    poses=q.poses(best)
    remaining=deadline-clock()
    if open_contacts and record<q.origin-1.e-6 and remaining>exit_guard*.5+.001:
        t=clock()
        try:
            trial,opening=clear(order,items,poses,seconds=min(.06,remaining-exit_guard*.5),
                                geometry=geom)
            after=max(p[0]+order.shapes[it.shape].width for p,it in zip(trial,items))
            # Never replace a shortening by a longer-than-input or over-limit pose.
            if (opening['status']=='Optimal' and not opening.get('rejected') and
                    after<q.origin-1.e-6 and after<=order.max_length+1.e-9 and
                    after-record<=min(1.51e-5,.02*(q.origin-record))):
                opening.update(accepted=True,loss_mm=after-record)
                poses=trial
                record=after
            else:
                opening['accepted']=False
        except (ValueError,RuntimeError,ArithmeticError) as exc:
            opening=dict(accepted=False,error=str(exc))
        opening['wall_s']=clock()-t
    result=dict(xy=poses,length=record,scores=scores,edges=edges,bound=bound,
                meta=dict(method='sprint_v1',status=status,setup_s=setup,
                          history=history,reject=rejected,opening=opening))
    result['wall_s']=clock()-start
    return result
