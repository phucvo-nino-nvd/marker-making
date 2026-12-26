import numpy as np
from ._population_base import SCALE

class Fragments:
    def __init__(self,state,order,seed):
        self.rng=np.random.default_rng(np.random.SeedSequence([seed,181]))
        self.width=order.width
        self.heights=np.array([order.shapes[j].height for j in state.ids])
        self.store=None
        self.epoch=0
        self.best=np.inf
        self.age=0

    def observe(self,state,poses,children):
        lengths=np.max(poses[:,:,0]/SCALE+state.widths,axis=1)
        if lengths.min()<self.best-1e-7:
            self.best=lengths.min()
            self.age=0
        else:
            self.age+=1
        if self.age>=58:
            self.store=None
            self.epoch+=1
            self.age=0
            poses,lengths=poses[children:],lengths[children:]
            self.best=lengths.min()
        if self.store is not None:
            poses=np.concatenate([poses,self.store[0]])
            lengths=np.concatenate([lengths,self.store[1]])
        rank=np.argsort(lengths,kind="stable")
        _,indices=np.unique(np.floor(lengths[rank]*2),return_index=True)
        selected=rank[np.sort(indices)[:max(6,min(len(poses)//3,96))]]
        self.store=poses[selected],lengths[selected]

    def apply(self,state,seq,pitch,poses,children,fraction):
        frozen=np.zeros(len(seq),dtype=np.int32)
        if not children or self.store is None:
            return frozen
        rng=self.rng
        k=min(children,max(1,round(children*fraction)))
        # Use random lanes from the ordinary search's offspring. Leave its
        # immigrant lanes unchanged to preserve structural restarts.
        lanes=rng.choice(children,k,replace=False)
        archive,lengths=self.store
        index=np.floor(rng.random(k)**2.1*len(archive)).astype(np.intp)
        anchor=archive[index]
        x=anchor[:,:,0]/SCALE
        y=(anchor[:,:,1]>>1)*state.pitch
        angle=anchor[:,:,1]&1
        end=x+state.widths
        width=lengths[index,None]
        center=y+.5*self.heights
        # Cut a vertical or oblique front. Other lanes remove a spatial
        # neighbourhood near the current rightmost piece and rebuild it.
        front=rng.uniform(.36,.96,(k,1))*width
        keep=(x+state.widths*rng.random((k,1))
              +rng.uniform(-.35,.35,(k,1))*(center-self.width/2)<front)
        patch=rng.random(k)<.44
        if patch.any():
            rows=np.flatnonzero(patch)
            critical=np.argmax(end[rows],axis=1)
            cx=x[rows,critical]+state.widths[critical]*.32
            cy=center[rows,critical]
            dx=(x[rows]+.5*state.widths-cx[:,None])/width[rows]
            dy=(center[rows]-cy[:,None])/self.width
            reach=rng.uniform(.16,.5,(len(rows),1))
            keep[rows]=(dx*dx+dy*dy*.32>reach*reach)
        # Keeping any piece reaching the old length would preclude improvement.
        keep &= (end<width-.1)
        frozen[lanes]=keep.sum(axis=1)
        donor=seq[lanes]
        rank=np.argsort(donor>>2,axis=1)
        flags=np.take_along_axis(donor&3,rank,axis=1)
        if state.rotation=="set":
            # A member later reinserted can belong to an already anchored set.
            flags=angle.copy()
        else:
            inherited=angle+2*((state.angles<0)&state.both).astype(np.int32)
            flags=np.where(keep,inherited,flags)
        # Scatter donor identities in the inherited frame. Stable sorting
        # puts the inherited fragment first in ascending x, then the donor.
        order=np.argsort(np.where(keep,x,width+rank+1),axis=1,kind="stable")
        seq[lanes]=4*order+np.take_along_axis(flags,order,axis=1)
        poses[lanes]=anchor
        return frozen
