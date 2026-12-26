"""Local simultaneous compaction and geometric shadow prices.

Coordinates are original box minima in millimetres. Each price is normalized per
millimetre of relaxation along a unit-normal row. Bound is the last *restricted*
LP optimum, never a lower bound for the unconstrained packing problem.
"""
import ctypes as ct
from functools import lru_cache
from pathlib import Path
from time import perf_counter as clock

import highspy as hs
import numpy as np
import shapely

HERE=Path(__file__).resolve().parent
INF=hs.kHighsInf
F=np.float64
I=np.int32
_OK=hs.HighsStatus.kOk

@lru_cache(maxsize=1)
def _engine():
    lib=ct.CDLL(str(HERE.parent/"solver/target/release/libtxnfp.so"))
    p,i,d=ct.c_void_p,ct.c_int,ct.c_double
    for name,ret,args in [
        ('create',p,[]),('free',None,[p]),('add',i,[p,d,d,i,p]),
        ('planes',i,[p,i,p,p,d,i,p,p]),('margin',d,[p,i,p,p]),
        ('active',i,[p,p,p,i,p,p])]:
        f=getattr(lib,'geom_'+name)
        f.restype=ret
        f.argtypes=args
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

    def planes(self,ids,x,radius,raw=False):
        ptr=ct.POINTER(ct.c_double)()
        stats=np.empty(9,F)
        n=self.lib.geom_planes(self.obj,len(ids),ids.ctypes.data,x.ctypes.data,
                                radius,int(raw),ct.byref(ptr),stats.ctypes.data)
        if n<0: raise RuntimeError("NFP extraction")
        rows=np.ctypeslib.as_array(ptr,shape=(n,7)).copy() if n else np.empty((0,7),F)
        return rows,stats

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
        self.next=np.arange(n,dtype=I)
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
        self.scale=np.zeros(0,F)

    def length(self,x):
        return float(np.max(x[:,0]+self.size[:,0]))

    def poses(self,x):
        return [(float(z[0]),float(z[1]),int(turn)) for z,turn in zip(x,self.turn)]

    def trust(self,x,radius):
        delta=np.full(len(x),radius,F)
        delta[self.fixed]=0.
        _must(self.lp.changeColsBounds(2*self.n,self.col,(x-delta[:,None]).ravel(),
                                       (x+delta[:,None]).ravel()))

    def _append(self,rows,scale):
        m=len(rows)
        if not m: return
        a=rows[:,0].astype(I)*2
        b=rows[:,1].astype(I)*2
        idx=np.column_stack((a,a+1,b,b+1)).ravel()
        coef=rows[:,2:4]*scale[:,None]
        val=np.column_stack((-coef,coef)).ravel()
        # Omit zeros and negligible normals to keep the sparse basis clean.
        mask=np.abs(val)>1.e-12
        start=np.cumsum(np.r_[0,mask.reshape(m,4).sum(axis=1)[:-1]],dtype=I)
        _must(self.lp.addRows(m,rows[:,4]*scale,np.full(m,INF),int(mask.sum()),
                              start,idx[mask],val[mask]))
        self.scale=np.r_[self.scale,scale]
        self.cuts=np.vstack((self.cuts,rows))
        self.live=np.r_[self.live,np.ones(m,bool)]

    def update(self,rows):
        # Existing rows retain their indices and dual simplex basis. Disable
        # obsolete sides by free bounds. Re-activate an old side if it returns.
        keys=rows.view('V56').ravel().tolist()
        old=len(self.live)
        active=np.zeros(old,bool)
        fresh=[]
        seen=self.index
        for k,key in enumerate(keys):
            j=seen.get(key)
            if j is None:
                seen[key]=old+len(fresh)
                fresh.append(k)
            elif j<old:
                active[j]=True
        diff=np.flatnonzero(active!=self.live)
        if len(diff):
            lb=np.where(active[diff],self.cuts[diff,4],-INF)
            _must(self.lp.changeRowsBounds(len(diff),(4*self.n+diff).astype(I),lb,np.full(len(diff),INF)))
            self.live=active
        self._append(rows[fresh],np.ones(len(fresh),F))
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
        x=np.asarray(sol.col_value,F)[:-1].reshape(-1,2)
        x[:,0]=np.maximum(x[:,0],0.)
        x[:,1]=np.clip(x[:,1],0.,self.W-self.size[:,1])
        x[self.fixed]=self.anchor[self.fixed]
        return (x,sol),"optimal"

    def prices(self,x,sol):
        # Raw Lagrange multipliers are per scaled RHS. Convert back to mm.
        n=self.n
        lam=np.maximum(0.,np.asarray(sol.row_dual,F))
        walls=lam[:4*n].reshape(4,n)
        masses=lam[4*n:]*self.scale*self.live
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

def analyze(order,items,xy,seconds,seed):
    return compact(order,items,xy,seconds,seed)

def compact(order,items,xy,seconds,seed,*,radius=4.,rounds=10,geometry=None):
    """Always retain the input incumbent. The warm basis is local to this call."""
    start=clock()
    deadline=start+max(float(seconds),0.)
    q=LocalLP(order,items,xy,seed,geometry=geometry)
    x=best=q.anchor
    record=q.length(x)
    status='budget'
    scores=[0.]*q.n
    edges=[]
    bound=None
    history=[]
    init=clock()-start
    for iteration in range(rounds):
        if deadline-clock()<.0005:
            status='budget'
            break
        begin=clock()
        rows,counters=q.geom.planes(q.ids,x,radius)
        planes_end=clock()
        q.trust(x,radius)
        add,change=q.update(rows)
        pre=clock()
        answer,status=q.solve(deadline-pre)
        post=clock()
        if answer is None: break
        trial,sol=answer
        margin=q.geom.margin(q.ids,trial)
        if margin< -5.e-7:
            status='failed separation'
            break
        length=q.length(trial)
        if length>record+1.e-5:
            status='infeasible incumbent'
            break
        bound=float(sol.col_value[-1])
        scores,edges,diag=q.prices(trial,sol)
        change_mm=record-length
        if length<record:
            best=trial
            record=length
        history.append(dict(d=radius,nrows=len(rows),nnear=int(counters[0]),
                           ncells=int(counters[1]),nraw=int(counters[2]),ncache=int(counters[4]),
                           nadd=add,nflip=change,nstored=len(q.live),
                           before_mm=float(counters[5]),margin=margin,length=length,
                           steps=int(q.lp.getInfo().simplex_iteration_count),
                           planes_s=planes_end-begin,build_s=pre-planes_end,
                           solve_s=post-pre,round_s=clock()-begin,**diag))
        x=trial
        if diag['trust_mass']>1.e-7:
            radius=min(75.,radius*2.)
        elif diag['artificial_mass']>1.e-7:
            radius=max(.25,min(radius,2.))
        elif change_mm<=1.e-6:
            status='local'
            break
        if iteration>1 and change_mm<=1.e-7 and history[-2]['length']<=length+1.e-7:
            status='degenerate'
            break
    result=dict(xy=q.poses(best),scores=scores,edges=edges,length=record,bound=bound,
                meta=dict(method='cdt_cfsr_v1',status=status,setup_s=init,
                          history=history))
    result['wall_s']=clock()-start
    return result

