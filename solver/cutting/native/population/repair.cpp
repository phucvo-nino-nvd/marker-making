// Spatial repair adapter. Use the frozen product's grid and vectorized
// decoder, but start from a checked fragment in a parent's coordinate frame.
#include "kernel.cpp"

namespace {
using namespace pop;

bool fill(Grid g, Batch b, int lane, int kept) {
    pop::Placed prior[MAX_ITEMS];
    int pitch=b.pitch[lane];
    for (int k=0;k<b.n;++k) {
        int code=b.order[lane*b.n+k], item=code>>2;
        int id=2*b.ids[item]+(code&1);
        Box f=g.box[id];
        int* dst=b.poses+2*(lane*b.n+item);
        if (k<kept) {
            int x=dst[0], r=dst[1]>>1;
            if ((k && x<prior[k-1].left) || x<0 || x>INT_MAX/4 ||
                r<0 || r+f.height>g.rows || (dst[1]&1)!=(id&1))
                return false;
            prior[k]={x,x+f.width,r,id};
            continue;
        }
        Key best=evaluate(g,prior,k,id,pitch,0);
        if (code&2) best=std::min(best,evaluate(g,prior,k,id^1,pitch,1));
        pop::Placed q=decode(best,g.rows-f.height,pitch,id,f.width);
        int j=k;
        while (j && prior[j-1].left>q.left) {
            prior[j]=prior[j-1];
            --j;
        }
        prior[j]=q;
        dst[0]=q.left;
        dst[1]=(q.row<<1)|(q.id&1);
    }
    return true;
}
} // namespace

extern "C" int repair_batch(void* raw,int n,int count,int both,const int* ids,
                    const int* order,const int* pitch,int* poses,const int* frozen) {
    using namespace pop;
    if (!raw || n<1 || n>MAX_ITEMS || count<1 || count>4096) return -1;
    auto* table=static_cast<Table*>(raw);
    Grid g=table->grid();
    Batch b{n,count,both,ids,order,pitch,poses};
    int64_t bound=0;
    for (int j=0;j<n;++j) {
        if (ids[j]<0 || ids[j]>=g.forms/2) return -1;
        bound+=g.box[2*ids[j]].width;
    }
    if (bound>INT_MAX/4) return -1;
    int seen[MAX_ITEMS]{};
    for (int lane=0;lane<count;++lane) {
        if (frozen[lane]<0 || frozen[lane]>n ||
            pitch[lane]<-1000000 || pitch[lane]>1000000) return -1;
        for (int i=0;i<n;++i) {
            int code=order[lane*n+i];
            if (code<0 || code>=4*n || (!both && (code&2)) || seen[code>>2]==lane+1)
                return -1;
            seen[code>>2]=lane+1;
        }
        if (frozen[lane]==0) simulate(g,b,lane);
        else if (!fill(g,b,lane,frozen[lane])) return -1;
    }
    return 1;
}

namespace {
using Start = int (*)(void*,pop::Grid,pop::Batch,const int*);
struct Forward { void* cuda; const int* keep; Start launch; };
int bridge(void* p,pop::Grid grid,pop::Batch batch) {
    auto req=static_cast<Forward*>(p);
    return req->launch(req->cuda,grid,batch,req->keep);
}
}

extern "C" int repair_launch(void* raw,int n,int count,int both,const int* ids,
                    const int* order,const int* pitch,int* poses,const int* frozen,
                    void* cuda,Start launch) {
    if (!cuda || !launch) return -1;
    Forward req{cuda,frozen,launch};
    return pop_batch(raw,n,count,both,ids,order,pitch,poses,&req,bridge);
}
