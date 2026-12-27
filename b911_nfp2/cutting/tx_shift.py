"""D1.2. Shift to the original pose and tighten column bounds directly.
The sparse LP and its pricing use unit normals, irrespective of any row scaling.
"""
from types import SimpleNamespace
import numpy as np
if __package__:
    from .tx_dual import LocalLP,workspace,clock,_must,hs,INF,I,F
else:
    from tx_dual import LocalLP,workspace,clock,_must,hs,INF,I,F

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
            lb=np.where(live[diff],self.cuts[diff,4]*self.scale[diff],-INF)
            _must(self.lp.changeRowsBounds(len(diff),(self.n+diff).astype(I),lb,np.full(len(diff),INF)))
            self.live=live
        self._append(self.shift(rows[fresh]),np.ones(len(fresh),F))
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

