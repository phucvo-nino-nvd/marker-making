"""Preserve the rank-search stream and spend spare calls repairing fragments.

No partial construction order is treated as an exact encoding of a full
offspring. Generation g of the base stream therefore stays comparable to
generation g of the ordinary CPU decoder with the same seed and batch.
"""
import ctypes as ct
from functools import lru_cache
import math
import time

import numpy as np

from ._fragments import Fragments
from ._population_base import Population as Base, SCALE, _Island, population_available
from .native import LIB


@lru_cache(maxsize=1)
def _decoder():
    p,i=ct.c_void_p,ct.c_int
    lib=ct.CDLL(str(LIB/"libpopulation.so"))
    lib.repair_batch.argtypes=[p,i,i,i,p,p,p,p,p]
    lib.repair_batch.restype=i
    lib.repair_launch.argtypes=lib.repair_batch.argtypes+[p,p]
    lib.repair_launch.restype=i
    return lib


class Split(Base):
    """Maintain an independent repair archive beside the original island."""
    def __init__(self,*args,fraction=.5,**kw):
        if population_available():
            # Detect an older library before the first parallel batch. The
            # outer portfolio falls back to the native lane on load failure.
            _decoder()
        super().__init__(*args,**kw)
        self.fraction=fraction

    def search(self,items,seed,seconds=.25,initial=None,*,generations=None):
        self.seed=seed
        return super().search(items,seed,seconds,initial,generations=generations)

    def best(self,items):
        state=self.states.get(tuple(items))
        if state is not None and hasattr(state,"spatial_winner"):
            return state.decode(state.spatial_winner)
        return super().best(items)

    def _generation(self,state,batch,initial,gpu):
        if not hasattr(state,"fragments"):
            state.fragments=Fragments(state,self.native.order,self.seed)
            state.spatial_best=np.inf
            state.repair_due=True
        seq,pitch=state.random(batch)
        children=state.offspring(seq,pitch) if state.archive is not None else 0
        if initial is not None:
            state.warm(seq,pitch,initial)
        m=0
        # Probe a spatial alternative right after base improvements and while
        # they are scarce. Raw archive selection never consumes these genes.
        if children and (state.repair_due or state.stall>=3 or state.generation%3==0):
            m=min(4096-batch,children,max(1,round(children*self.fraction)))
        count=batch+m
        poses=np.zeros((count,state.n,2),dtype=np.int32)
        frozen=np.zeros(count,dtype=np.int32)
        if m:
            sample=state.fragments.rng.choice(children,m,replace=False)
            seq=np.concatenate([seq,seq[sample]])
            pitch=np.concatenate([pitch,pitch[sample]])
            frozen[batch:]=state.fragments.apply(state,seq[batch:],pitch[batch:],poses[batch:],m,1.)
        args=(self.ptr,state.n,count,state.both,state.ids.ctypes.data,seq.ctypes.data,
              pitch.ctypes.data,poses.ctypes.data,frozen.ctypes.data)
        if gpu[0]:
            ok=_decoder().repair_launch(*args,gpu[0],self._accelerator.mod.pop_cuda_repair)
        else:
            ok=_decoder().repair_batch(*args)
        if ok!=1:
            return None
        prev,epochs=state.best,state.restarts
        length,winner=state.observe(seq[:batch],pitch[:batch],poses[:batch],children,self.restart)
        state.repair_due=state.best<prev
        state.fragments.observe(state,poses,children)
        if m:
            lengths=np.max(poses[batch:,:,0]/SCALE+state.widths,axis=1)
            index=int(np.argmin(lengths))
            if lengths[index] < length:
                length,winner=lengths[index],poses[batch+index]
                self.stats["anchored_wins"]+=1
                if length<state.spatial_best:
                    self.stats["anchored_new_best"]+=1
                    state.repair_due=True
        if length<state.spatial_best:
            state.spatial_best=length
            state.spatial_winner=winner.copy()
        self.stats["generations"]+=1
        self.stats["restarts"]+=state.restarts-epochs
        self.stats["cuda_layouts" if gpu[0] else "cpu_layouts"]+=count
        self.stats["anchored_layouts"]+=int(np.count_nonzero(frozen))
        self.stats["inherited_items"]+=int(frozen.sum())
        return length,winner

    def _search(self,state,deadline,initial,generations,gpu):
        winner,best,done=None,math.inf,0
        cpu_batch=max(4,min(40,int(22*(80/state.n)**2*96/self.rows)))
        if gpu[0] and not hasattr(self._accelerator.mod,"pop_cuda_repair"):
            return super()._search(state,deadline,initial,generations,gpu)
        while generations is None or done<generations:
            t=time.monotonic()
            if t>=deadline:
                break
            if gpu[0] and not self._available():
                gpu=(None,None)
            batch=self.batch or (512 if gpu[0] else cpu_batch)
            if not gpu[0] and generations is None:
                estimate=state.seconds_per_layout or (.0017*(state.n/80)**2*self.rows/96)
                remaining=int((deadline-t)/max(estimate,1e-6))
                if remaining<1 and done:
                    break
                batch=max(1,min(batch,remaining))
            proposal=self._generation(state,batch,initial if not done else None,gpu)
            if proposal is None:
                if gpu[0]:
                    self.stats["cuda_failure"]+=1
                    self.cooldown=time.monotonic()+30.
                    self.release_device()
                    gpu=(None,None)
                    continue
                self.stats["failed"]+=1
                break
            length,candidate=proposal
            if length<best:
                winner,best=candidate.copy(),length
            done+=1
            if not gpu[0]:
                dt=(time.monotonic()-t)/batch
                state.seconds_per_layout=.65*(state.seconds_per_layout or dt)+.35*dt
        return state.decode(winner) if winner is not None else None


Population = Split
