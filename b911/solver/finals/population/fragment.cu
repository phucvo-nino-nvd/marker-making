// CUDA backend for partially preserved sublayouts. Include the
// product decoder so one lease, stream, grid and set of buffers remain in use.
#include "kernel.cu"
#include <vector>

namespace pop {
namespace {
template<bool both> __global__ void restore(Grid g,Batch b) {
    extern __shared__ Placed prior[];
    __shared__ Key warp[32];
    __shared__ int where;
    __shared__ Placed add;
    int lane=blockIdx.x;
    int t=threadIdx.x;
    int row=both ? t>>1 : t;
    int flip=both ? t&1 : 0;
    int pitch=b.pitch[lane];
    Placed* old=prior;
    Placed* next=prior+b.n;
    int base=lane*b.n;
    int frozen=b.order[base]>>12;
    for (int j=t;j<frozen;j+=blockDim.x) {
        int item=(b.order[base+j]&4095)>>2;
        const int* pose=b.poses+2*(base+item);
        int id=2*b.ids[item]+(pose[1]&1);
        old[j]={pose[0],pose[0]+g.box[id].width,pose[1]>>1,id};
    }
    __syncthreads();
    for (int k=frozen;k<b.n;++k) {
        int code=b.order[base+k]&4095,item=code>>2;
        int id=2*b.ids[item]+(code&1);
        Box f=g.box[id];
        int top=g.rows-f.height;
        Key best=~Key(0);
        if (row<=top && (!flip || (code&2))) {
            int x=leftmost(g,old,k,id^flip,row,f.width);
            best=key(x,pitch,row,top,flip);
        }
        best=reduce(best);
        if (!(t&31)) warp[t>>5]=best;
        __syncthreads();
        if (t<32) {
            best=t<int(blockDim.x/32) ? warp[t] : ~Key(0);
            best=reduce(best);
            if (!t) {
                add=decode(best,top,pitch,id,f.width);
                int low=0, high=k;
                while (low<high) {
                    int mid=(low+high)/2;
                    if (old[mid].left<=add.left) low=mid+1;
                    else high=mid;
                }
                where=low;
                int* answer=b.poses+2*(base+item);
                answer[0]=add.left;
                answer[1]=(add.row<<1)|(add.id&1);
            }
        }
        __syncthreads();
        for (int j=t;j<=k;j+=blockDim.x)
            next[j]=j==where ? add : old[j-(j>where)];
        Placed* tmp=old;
        old=next;
        next=tmp;
        __syncthreads();
    }
}

int repaired(Decoder& d,Grid g,Batch b,const int* count) {
    size_t total=size_t(b.n)*b.count;
    std::vector<int> permutation(b.order,b.order+total);
    for (int lane=0;lane<b.count;++lane) {
        int kept=count[lane];
        if (kept<0 || kept>b.n) return -1;
        int last=0;
        for (int j=0;j<kept;++j) {
            int code=permutation[lane*b.n+j], item=code>>2;
            int id=2*b.ids[item]+(code&1);
            int* xy=b.poses+2*(lane*b.n+item);
            int r=xy[1]>>1;
            if (xy[0]<last || xy[0]>0x1fffffff || r<0 ||
                r+g.box[id].height>g.rows || (xy[1]&1)!=(id&1)) return -1;
            last=xy[0];
        }
        permutation[lane*b.n]|=kept<<12;
    }
    if (d.stale) {
        d.boxes.upload(g.box,g.forms,d.stream);
        d.bands.upload(g.bands,size_t(g.forms)*g.forms*g.rows*4,d.stream);
        d.stale=false;
    }
    g.box=d.boxes.p;
    g.bands=d.bands.p;
    b.ids=d.ids.upload(b.ids,b.n,d.stream);
    b.order=d.order.upload(permutation.data(),total,d.stream);
    b.pitch=d.pitch.upload(b.pitch,b.count,d.stream);
    int* output=b.poses;
    b.poses=d.poses.upload(output,2*total,d.stream);
    size_t scratch=2*b.n*sizeof(Placed);
    if (b.both) restore<true><<<b.count,2*g.rows,scratch,d.stream>>>(g,b);
    else restore<false><<<b.count,g.rows,scratch,d.stream>>>(g,b);
    check(cudaGetLastError());
    check(cudaMemcpyAsync(output,b.poses,2*total*sizeof(int),cudaMemcpyDeviceToHost,d.stream));
    check(cudaStreamSynchronize(d.stream));
    return 1;
}
} // namespace
} // namespace pop

extern "C" int pop_cuda_repair(void* p,pop::Grid g,pop::Batch b,const int* count) {
    if (!p) return -1;
    try { return pop::repaired(*static_cast<pop::Decoder*>(p),g,b,count); }
    catch (...) { return -1; }
}
