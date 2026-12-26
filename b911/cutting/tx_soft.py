"""Permit temporary overlap when replacing an expensive piece by a smaller one."""
import numpy as np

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
