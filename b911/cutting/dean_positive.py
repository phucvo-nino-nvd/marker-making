"""Open exact contacts by a tiny physical separation before the official check.
Independent gap variables prevent an unmovable pair from blocking all others.
The unit of this LP is gap millimetres, not one millimetre.
"""
from __future__ import annotations
from time import perf_counter as clock
import numpy as np
from .dean_robust import workspace
from .dean_dual import hs,F,I,INF,_must

def clear(order,items,xy,*,gap=1.e-7,units=150.,mode='soft',seconds=.07,geometry=None,cap=None):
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

