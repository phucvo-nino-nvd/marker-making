"""Exact nearest placement on NFP cells for an in-memory order only."""
import ctypes as ct
import math
import numpy as np

class Oracle:
    def __init__(self, geometry):
        self.geom=geometry
        self.f=geometry.lib.nfp_project
        p,i=ct.c_void_p,ct.c_int
        self.f.argtypes=[p,i,p,p,i,i,i,i,p,p]
        self.f.restype=i
        self.calls=self.pops=self.opened=self.capped=self.failed=0
        self.args=np.empty(6,np.float64)
        self.out=np.empty(5,np.float64)

    def project(self, ids, xy, piece, turn_id, goal, bounds, *, ignore=-1, cap=400):
        """Return nearest feasible box-minimum, or None on failure or budget."""
        if not (ids.dtype==np.int32 and xy.dtype==np.float64 and ids.flags.c_contiguous
                and xy.flags.c_contiguous and ids.ndim==1 and xy.shape==(len(ids),2)
                and 0<=piece<len(ids) and turn_id in (ids[piece],int(ids[piece])^1)):
            raise ValueError('invalid NFP query')
        self.args[:2]=goal
        self.args[2:]=bounds
        if not np.isfinite(self.args).all(): raise ValueError('nonfinite query')
        rc=self.f(self.geom.obj,len(ids),ids.ctypes.data,xy.ctypes.data,piece,int(turn_id),
                  ignore,cap,self.args.ctypes.data,self.out.ctypes.data)
        self.calls+=1
        if rc in (-1,-3): raise RuntimeError(f'NFP geometry {rc}')
        self.pops+=int(self.out[2])
        self.opened+=int(self.out[3])
        if rc==-2: self.capped+=1
        if rc!=1:
            self.failed+=1
            return None
        if not math.isfinite(self.out[0]+self.out[1]): raise ArithmeticError('nonfinite witness')
        return self.out[:2].copy()

    def stats(self):
        return dict(calls=self.calls,pops=self.pops,cells=self.opened,capped=self.capped,failed=self.failed)

    def gls(self, ids, xy, piece, length, width, rounds=6):
        if not (ids.dtype==np.int32 and xy.dtype==np.float64 and ids.flags.c_contiguous
                and xy.flags.c_contiguous and ids.ndim==1 and xy.shape==(len(ids),2)
                and xy.flags.writeable and 0<=piece<len(ids)):
            raise ValueError('invalid GLS query')
        f=self.geom.lib.nfp_gls
        p,i,d=ct.c_void_p,ct.c_int,ct.c_double
        f.argtypes=[p,i,p,p,i,d,d,i,p]
        f.restype=i
        stats=np.zeros(4)
        status=f(self.geom.obj,len(ids),ids.ctypes.data,xy.ctypes.data,piece,length,width,
                 rounds,stats.ctypes.data)
        if status<0: raise RuntimeError('GLS geometry')
        if status==0: return None
        return stats
