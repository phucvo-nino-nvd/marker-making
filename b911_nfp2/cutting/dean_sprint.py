"""Fast local LP for short, repeated calls. No saved state is an input."""
from __future__ import annotations
from time import perf_counter as clock
from types import SimpleNamespace
import numpy as np
from .dean_refined import Shifted,F,I,INF,_must
from .dean_robust import workspace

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

    def change(self,rows):
        keys=rows.view('V56').ravel().tolist()
        k=len(self.live)
        required=np.zeros(k,bool)
        fresh=[]
        for i,key in enumerate(keys):
            j=self.index.get(key)
            if j is None:
                self.index[key]=k+len(fresh)
                fresh.append(i)
            elif j<k:required[j]=True
        changed=np.flatnonzero(required!=self.live)
        if len(changed):
            lb=np.where(required[changed],self.cuts[changed,4],-INF)
            _must(self.lp.changeRowsBounds(len(changed),(self.offset+changed).astype(I),lb,np.full(len(changed),INF)))
            self.live=required
        self._append(self.shift(rows[fresh]),np.ones(len(fresh)))
        return len(fresh),len(changed)

    def prices(self,x,sol):
        right=np.zeros(self.n)
        right[self.ends]=sol.row_dual[:self.offset]
        y=SimpleNamespace(col_dual=sol.col_dual,row_dual=np.r_[right,sol.row_dual[self.offset:]])
        return super().prices(x,y)

def compact(order,items,xy,seconds,seed,*,rounds=5,radius=8.,pull=0.,growth=1.6,
            cap=32.,options=None,trim=True,geometry=None,guard=0.00004):
    start=clock()
    deadline=start+seconds
    geom=workspace(order) if geometry is None else geometry
    cfg={'simplex_update_limit':50}
    if options:cfg.update(options)
    reach=sum(min(cap,radius*growth**k)+pull for k in range(rounds))
    q=Narrow(order,items,xy,seed,reach=reach,geometry=geom,options=cfg)
    setup=clock()-start
    safety=min(.2*seconds,guard*q.n+.001)
    x=best=q.anchor
    record=q.origin
    bound=None
    scores=[0.]*q.n
    edges=[]
    history=[]
    status='budget'
    reject=None
    for it in range(rounds):
        t0=clock()
        if t0>deadline-safety:
            status='budget'
            break
        d=min(cap,radius*growth**it)
        q.trust(x,d,pull)
        rows,stats=q.geom.planes(q.ids,x,d+.5*pull)
        if trim:rows=q.filter(x,rows)
        t1=clock()
        nadd,nchange=q.change(rows)
        t2=clock()
        answer,status=q.solve(deadline-t2-safety)
        t3=clock()
        if answer is None:break
        trial,sol=answer
        margin=q.geom.margin(q.ids,trial)
        length=q.length(trial)
        est=q.origin+float(sol.col_value[-1])
        if margin< -5.e-7 or abs(length-est)>1.e-5 or length>record+1.e-6:
            status='numerical'
            reject=dict(margin=margin,length=length,estimated=est)
            break
        scores,edges,diag=q.prices(trial,sol)
        bound=est
        gain=record-length
        if gain>0.:
            best=trial
            record=length
        x=trial
        history.append(dict(d=d,margin=margin,nrows=len(rows),nraw=int(stats[2]),ends=q.offset,
                           nadd=nadd,nchange=nchange,length=record,steps=q.lp.getInfo().simplex_iteration_count,
                           planes_s=t1-t0,build_s=t2-t1,solve_s=t3-t2,round_s=clock()-t0,**diag))
        if diag['trust_mass']<1.e-7 and diag['artificial_mass']<1.e-7 and gain<1.e-6:
            status='local'
            break
        if it>1 and history[-3]['length']<record+1.e-6:
            status='degenerate'
            break
    result=dict(xy=q.poses(best),length=record,bound=bound,scores=scores,edges=edges,
                meta=dict(method='narrow_v1',status=status,setup_s=setup,history=history,reject=reject))
    result['wall_s']=clock()-start
    return result

