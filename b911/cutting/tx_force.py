"""Directional sensitivity for proposing, never certifying, grade exchanges."""
import numpy as np

class Directional:
    bins=32
    def __init__(self,order,q):
        angles=np.arange(self.bins)*(2*np.pi/self.bins)
        basis=np.vstack((np.cos(angles),np.sin(angles)))
        self.h=np.array([((np.asarray(s.points)-.5*z)@basis).max(axis=0)
                         for s,z in zip(order.shapes,q.geom.size)])
        self.forces=np.zeros((q.n,self.bins))
        self.recent=set()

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
            np.add.at(f,(piece,idx),lam[n+u]*q.scale[u])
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
