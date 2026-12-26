#include "grid.hpp"
#include <cuda_runtime.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>

namespace pop {
namespace {

__device__ __forceinline__ Key reduce(Key x) {
#pragma unroll
    for (int s=16;s;s>>=1) {
        Key y=__shfl_down_sync(0xffffffffu,x,s);
        x=x<y ? x : y;
    }
    return x;
}

// Each block handles a complete permutation. A thread proposes one vertical
// position and orientation. The old boxes stay sorted across insertions.
template<bool both> __global__ void construct(Grid g, Batch b) {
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
    for (int k=0;k<b.n;++k) {
        int code=b.order[lane*b.n+k], item=code>>2;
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
                int* answer=b.poses+2*(lane*b.n+item);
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

void check(cudaError_t rc) {
    if (rc!=cudaSuccess) throw rc;
}

template<typename T> struct Array {
    T* p=nullptr;
    size_t size=0;
    ~Array() { if (p) cudaFree(p); }
    T* reserve(size_t count) {
        if (size<count) {
            if (p) {
                check(cudaFree(p));
                p=nullptr;
                size=0;
            }
            check(cudaMalloc(&p,count*sizeof(T)));
            size=count;
        }
        return p;
    }
    T* upload(const T* src,size_t count,cudaStream_t stream) {
        check(cudaMemcpyAsync(reserve(count),src,count*sizeof(T),cudaMemcpyHostToDevice,stream));
        return p;
    }
};

// Lifetime is one lease. Keep the grid resident across generations and
// mixes. Release every allocation before the caller unlocks.
struct Decoder {
    cudaStream_t stream=nullptr;
    Array<Box> boxes;
    Array<int> bands,ids,order,pitch,poses;
    bool stale=true;
    ~Decoder() { if (stream) cudaStreamDestroy(stream); }

    bool open(const char* uuid) {
        const char* visible=std::getenv("CUDA_VISIBLE_DEVICES");
        const char* granted=std::getenv("IU_CUDA_UUID");
        if (!uuid || !visible || !granted || std::strcmp(visible,uuid) || std::strcmp(granted,uuid))
            return false;
        int count=0;
        check(cudaGetDeviceCount(&count));
        if (count!=1) return false;
        cudaDeviceProp dev{};
        check(cudaGetDeviceProperties(&dev,0));
        char found[64]="GPU-";
        size_t pos=4;
        for (int i=0;i<16;++i) {
            if (i==4 || i==6 || i==8 || i==10) found[pos++]='-';
            pos+=std::sprintf(found+pos,"%02x",unsigned(static_cast<unsigned char>(dev.uuid.bytes[i])));
        }
        if (std::strcmp(found,uuid)) return false;
        int low,high;
        check(cudaDeviceGetStreamPriorityRange(&low,&high));
        check(cudaStreamCreateWithPriority(&stream,cudaStreamNonBlocking,low));
        return true;
    }

    void run(Grid g,Batch b) {
        if (stale) {
            boxes.upload(g.box,g.forms,stream);
            bands.upload(g.bands,size_t(g.forms)*g.forms*g.rows*4,stream);
            stale=false;
        }
        g.box=boxes.p;
        g.bands=bands.p;
        b.ids=ids.upload(b.ids,b.n,stream);
        size_t count=size_t(b.n)*b.count;
        int* out=b.poses;
        b.order=order.upload(b.order,count,stream);
        b.pitch=pitch.upload(b.pitch,b.count,stream);
        b.poses=poses.reserve(2*count);
        size_t scratch=2*b.n*sizeof(Placed);
        if (b.both) construct<true><<<b.count,2*g.rows,scratch,stream>>>(g,b);
        else construct<false><<<b.count,g.rows,scratch,stream>>>(g,b);
        check(cudaGetLastError());
        check(cudaMemcpyAsync(out,b.poses,2*count*sizeof(int),cudaMemcpyDeviceToHost,stream));
        check(cudaStreamSynchronize(stream));
    }
};
} // namespace
} // namespace pop

extern "C" {
void* pop_cuda_create(const char* uuid) {
    try {
        auto p=std::make_unique<pop::Decoder>();
        return p->open(uuid) ? p.release() : nullptr;
    } catch (...) { return nullptr; }
}
void pop_cuda_destroy(void* p) { delete static_cast<pop::Decoder*>(p); }
void pop_cuda_refresh(void* p) { static_cast<pop::Decoder*>(p)->stale=true; }
int pop_cuda_batch(void* p,pop::Grid g,pop::Batch b) {
    if (!p) return -1;
    try {
        static_cast<pop::Decoder*>(p)->run(g,b);
        return 1;
    } catch (...) { return -1; }
}
}
