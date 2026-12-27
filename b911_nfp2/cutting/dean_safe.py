"""Compact a feasible incumbent under a subsecond solver budget, then certify upstream.

Keep the original items, anchors and orientations. At return, length always comes
from the final box positions. Bound and prices concern the pre-clearance LP only.
"""
from __future__ import annotations
from time import perf_counter as clock
import numpy as np
from .dean_sprint import Narrow
from .dean_robust import workspace
from .dean_positive import clear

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
        adds,changes=q.change(rows)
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

def analyze(order,items,xy,seconds,seed):
    return compact(order,items,xy,seconds,seed)

