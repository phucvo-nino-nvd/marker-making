"""Exact residual branch and bound for the unrestricted four-size master."""
import ctypes as ct
import time
from functools import lru_cache
from pathlib import Path
from collections import Counter
import math

import highspy
import numpy as np

from . import master


def bind(path):
    fn=ct.CDLL(str(path)).tx_reduced
    p=ct.c_void_p
    fn.argtypes=[ct.c_int,p,p,p,p,p,ct.c_double,p,p]
    fn.restype=ct.c_int
    return fn


def scale(costs):
    # IEEE doubles are dyadic rationals. Keep all bits when possible.
    if not all(math.isfinite(x) and x>0 for x in costs):
        return None
    q=[float(x).as_integer_ratio() for x in costs]
    d=max(den for _,den in q)
    a=[num*(d//den) for num,den in q]
    if min(a)<=0 or max(a)>=2**63:
        return None
    return np.asarray(a,dtype=np.int64)


def exact(fn,target,lengths,seconds,warm=(),info=None):
    """Return (plan, prices). On timeout return the feasible warm plan.

    info["optimal"] is true only when certified by the integer search.
    The caller may continue with the normal integer solver on other outcomes.
    """
    if info is None: info={}
    info.update(optimal=False,status=-10)
    started=time.monotonic()
    if warm and (master.products(warm)!=target or len(dict(warm))!=len(warm) or
                 any(h<=0 or int(h)!=h or m not in lengths for m,h in warm)):
        warm=()
    if seconds<=0 or not lengths or len(lengths)>20000 or len(target)!=4:
        return warm,None
    if min(target)<0 or max(target)>4096 or any(len(m)!=4 or max(m)>128 or min(m)<0 or not sum(m) for m in lengths):
        return warm,None
    costs=list(lengths.values())
    scaled=scale(costs)
    if scaled is None:
        return warm,None
    mixes=list(lengths)
    n=len(mixes)
    a=np.asarray(mixes,dtype=np.int32)
    d=np.asarray(target,dtype=np.int32)
    f=highspy.Highs()
    f.setOptionValue("output_flag",False)
    f.setOptionValue("threads",1)
    f.setOptionValue("parallel","off")
    f.setOptionValue("solver","simplex")
    f.setOptionValue("time_limit",float(seconds))
    ii,jj=np.nonzero(a)
    f.addRows(4,d,d,0,[],[],[])
    f.addCols(n,costs,np.zeros(n),np.full(n,highspy.kHighsInf),len(ii),
              np.searchsorted(ii,np.arange(n)),jj,a[ii,jj])
    f.run()
    opt=f.getSolution()
    prices=tuple(opt.row_dual) if opt.dual_valid else None
    if f.getModelStatus()!=highspy.HighsModelStatus.kOptimal:
        info["status"]=-11
        return warm,prices
    status,basis=f.getBasicVariables()
    if status!=highspy.HighsStatus.kOk:
        info["status"]=-12
        return warm,prices
    b=np.ascontiguousarray(basis,dtype=np.int32)
    if b.shape!=(4,):
        return warm,prices
    incumbent=dict(warm)
    start=np.asarray([incumbent.get(m,0) for m in mixes],dtype=np.int32)
    out=np.zeros(n,dtype=np.int32)
    stats=np.zeros(3,dtype=np.int64)
    setup=time.monotonic()-started
    if setup>=seconds:
        info["status"]=-13
        return warm,prices
    code=fn(n,d.ctypes.data,a.ctypes.data,scaled.ctypes.data,b.ctypes.data,start.ctypes.data,
            seconds-setup,out.ctypes.data,stats.ctypes.data)
    info.update(status=code,optimal=code in (1,2),setup_s=setup,det=int(stats[0]),
                pops=int(stats[1]),expanded=int(stats[2]),lp_mm=f.getObjectiveValue())
    if code not in (2,4):
        return warm,prices
    plan=tuple(sorted((m,int(h)) for m,h in zip(mixes,out) if h))
    assert master.products(plan)==target and all(h>0 for _,h in plan)
    assert not warm or master.cost(plan,lengths)<=master.cost(warm,lengths)+1e-6
    return plan,prices


@lru_cache(maxsize=1)
def native():
    try:
        return bind(Path(__file__).resolve().parents[1]/"solver/target/release/libreduced.so")
    except (OSError,AttributeError):
        return None


totals=Counter()


def hybrid(order,lengths,seconds,warm=()):
    """Keep the original HiGHS solver as an in-budget fallback.

    All ranking and admission checks stay in the planner. Mutable diagnostics
    count calls only. No columns, prices or layouts are cached across solves.
    """
    if seconds<=0 or not lengths:
        return (),None
    start=time.monotonic()
    fn=native()
    if fn is None or seconds<.008:
        return master._highs(order,lengths,seconds,warm)
    info={}
    plan,prices=exact(fn,order,lengths,min(.055,seconds*.68),warm,info)
    used=time.monotonic()-start
    totals["calls"]+=1
    totals["seconds"]+=used
    totals["status_"+str(info["status"])]+=1
    if info["optimal"]:
        return plan,prices
    remaining=seconds-used-.001
    if remaining>=.002:
        totals["fallback"]+=1
        other,dual=master._highs(order,lengths,remaining,plan)
        if other and (not plan or master.cost(other,lengths)<master.cost(plan,lengths)):
            plan=other
        prices=dual or prices
    return plan,prices
