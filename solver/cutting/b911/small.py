"""One lane nesting few-set markers with the NFP core (TesseraX nest.cpp), kept alive for the whole order."""
import math,os,select,subprocess
from itertools import product
from time import monotonic as clock
from .. import master
from ..native import B911_DIR

MOST=110  # pieces per marker; above this the strip lanes pack better

def corner(points,angle):
    g=-1. if angle else 1.
    return min(g*x for x,_ in points),min(g*y for _,y in points)

class Core:
    def __init__(self,order,seed,alive):
        self.alive=alive;self.buf=b'';self.ids={}
        self.points=[sh.points for sh in order.shapes]
        self.p=subprocess.Popen([B911_DIR / 'nest'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        self.send(f'{order.width!r} free_180 1 {seed%1000003} 0.85 0.1 0 {len(self.points)}',
                  *(f'{len(v)} '+' '.join(f'{float(x)!r} {float(y)!r}' for x,y in v) for v in self.points))
    def send(self,*lines):
        self.p.stdin.write(('\n'.join(lines)+'\n').encode());self.p.stdin.flush()
    def line(self):
        while b'\n' not in self.buf:
            if not self.alive():return None
            if select.select([self.p.stdout],[],[],.02)[0]:
                got=os.read(self.p.stdout.fileno(),65536)
                if not got:raise RuntimeError('nest core stopped')
                self.buf+=got
        row,self.buf=self.buf.split(b'\n',1)
        return row.split()
    def nest(self,mix,items,seconds):
        """Continue this mix from its best layout so far. Poses in the order of items, or None."""
        if mix not in self.ids:
            self.ids[mix]=len(self.ids)
            self.send(f'MARK {self.ids[mix]} {len(items)}',*(f'{it.shape} 0 {3 if it.angle<0 else 2 if it.angle==180 else 1} 0' for it in items))
        k=self.ids[mix]
        self.send(f'RACE {seconds:.3f} 1',f'1 {k} 1',f'GET {k}')
        if self.line() is None:return None
        head=self.line();poses=[]
        for _ in range(int(head[0]) if head else 0):
            row=self.line()
            if row is None:return None
            a=180 if row[2]==b'1' else 0
            u,v=corner(self.points[int(row[0])],a)
            poses.append((float(row[3])+u,float(row[4])+v,a))
        return poses or None
    def close(self):
        self.p.kill();self.p.wait();self.p.stdin.close() if not self.p.stdin.closed else None;self.p.stdout.close()

def run(s,lane):
    o,stats=s.o,s.logs[lane]
    top=[MOST//c if d and c else 0 for c,d in zip(o.counts,o.demand)]
    mixes={}
    for m in product(*(range(min(t,d)+1) for t,d in zip(top,o.demand))):
        n=sum(a*b for a,b in zip(m,o.counts))
        if any(m) and 8<=n<=MOST and master.max_layers(m,o.demand) and o.fits_bounds(m):mixes[m]=n
    if not mixes:return
    whole=o.ideal(tuple(o.demand));runs={};best={};core=None
    try:
        t=clock();core=Core(o,s.s.seed+lane,s.alive)
        if core.line() is None:return
        stats['nfp_tables_s']=clock()-t
        while s.alive():
            if not s.data:s.stop.wait(.004);continue
            measured,warm,prices,_,_=s.data
            if not prices:s.stop.wait(.01);continue
            use=sum(h*measured[m] for m,h in warm if m in measured)
            eff=whole/use if use else .85
            if best:eff=max(eff,max(o.ideal(m)/L for m,L in best.items()))
            def score(m):
                ideal=o.ideal(m);k=runs.get(m,0)
                L=min(best.get(m,math.inf),measured.get(m,math.inf)) if k else ideal/eff
                L-=.012*L/(1+k)
                return (sum(a*b for a,b in zip(prices,m))-L)/L+.012*master.max_layers(m,o.demand)*ideal/whole
            for m in sorted(mixes,key=score,reverse=True):
                if s.claim.acquire(lane,m):break
            else:s.stop.wait(.01);continue
            s.claim.begin(lane,m);t=clock()
            try:
                budget=min(1.5+.045*mixes[m],s.end-t-.12)
                if budget<.4:return
                items=o.items(m)
                q=core.nest(m,items,budget)
                runs[m]=runs.get(m,0)+1;stats['nfp_jobs']+=1
                if q:
                    L=max(x+o.shapes[it.shape].width for it,(x,y,a) in zip(items,q))
                    if L<best.get(m,math.inf)-1e-6:
                        best[m]=L;stats['nfp_better']+=L<measured.get(m,math.inf)-1e-6
                        s.inbox.put((lane,m,q,clock()-t))
            finally:s.claim.release(lane,m)
    finally:
        stats['nfp_mixes']=len(best)
        if core:core.close()
