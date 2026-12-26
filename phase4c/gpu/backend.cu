#include "device.hpp"
#include <cuda_runtime.h>
#include <stdexcept>
#include <algorithm>

namespace iu4c {
constexpr double eps=1e-8;

__device__ double at(const Graph& g,const Line* lines,double y) {
    int k=int((y+g.half)*g.scale);
    int i=g.begin+g.first[k<0 ? 0 : (k>63 ? 63 : k)];
    while (i+1<g.end && lines[i].hi<=y) ++i;
    return lines[i].x0+(y-lines[i].lo)*lines[i].slope;
}

struct Span { double first,last,lo,hi; };
__global__ void tile(const Graph* graphs,const Line* lines,const Dual* obs,
                     int n,int m,double x,double* output,double* history,int* counts) {
    extern __shared__ Span spans[];
    int row=blockIdx.x,turn=blockIdx.y,q=turn*m+row;
    double y=reinterpret_cast<const double*>(obs+n)[row];
    for (int j=threadIdx.x;j<n;j+=blockDim.x) {
        const auto& o=obs[j];
        double d=y-o.y;
        Span s{o.first,o.last,0.,0.};
        if (o.last<=x+eps || fabs(d)>=o.hh-eps) s.last=x;
        else {
            s.hi=o.x+at(graphs[o.right[turn]],lines,d);
            s.lo=o.x-at(graphs[o.left[turn]],lines,-d);
        }
        spans[j]=s;
    }
    __syncthreads();
    if (threadIdx.x) return;
    int size=0;
#ifndef IU_GPU_NO_PAIRS
    int pairs=0;
#endif
    for (int j=0;j<n;++j) {
        Span s=spans[j];
        if (s.first>=x-eps) break;
        if (s.last<=x+eps) continue;
        if (s.hi>x+eps) {
            if (s.lo>=x-eps) spans[size++]=s;
            else {
                x=s.hi;
                for (int k=0;k<size;) {
                    Span p=spans[k];
                    if (p.lo>=x-eps) {++k;continue;}
                    spans[k]=spans[--size];
                    if (p.hi>x+eps) {x=p.hi;k=0;}
                }
            }
        }
#ifndef IU_GPU_NO_PAIRS
        history[q*n+pairs++]=x;
#endif
    }
#ifndef IU_GPU_NO_PAIRS
    counts[q]=pairs;
#endif
    output[q]=x;
}

// Logical CPU pair count: the adaptive scan stops at the first frontier
// reaching the actual cutoff. A zero cutoff marks an untouched query.
__global__ void count_until(const double* history,int* counts,const double* cutoff,int n,int m) {
    int i=blockIdx.x*blockDim.x+threadIdx.x;
    if (i>=m) return;
    if (cutoff[i]==0.) { counts[i]=0;return; }
    int l=0,r=counts[i];
    while (l<r) {
        int k=(l+r)/2;
        if (history[i*n+k]<cutoff[i]) l=k+1;
        else r=k;
    }
    counts[i]=l<counts[i] ? l+1 : l;
}

static void check(cudaError_t e) {
    if (e!=cudaSuccess) throw std::runtime_error(cudaGetErrorString(e));
}
template<class T> struct Buffer {
    T* gpu=nullptr;
    T* host=nullptr;
    size_t capacity=0;
    ~Buffer() {
        if (gpu) cudaFree(gpu);
        if (host) cudaFreeHost(host);
    }
    bool grow(size_t n,bool pinned=false) {
        if (n<=capacity) return false;
        if (gpu) { check(cudaFree(gpu));gpu=nullptr; }
        if (host) { check(cudaFreeHost(host));host=nullptr; }
        capacity=std::max(n,std::max<size_t>(1024,capacity*2));
        check(cudaMalloc(&gpu,capacity*sizeof(T)));
        if (pinned) check(cudaMallocHost(&host,capacity*sizeof(T)));
        return true;
    }
    void append(const T* source,int count,int previous,uint64_t* stats) {
        if (grow(count)) previous=0;
        if (count==previous) return;
        size_t bytes=(count-previous)*sizeof(T);
        check(cudaMemcpyAsync(gpu+previous,source+previous,bytes,cudaMemcpyHostToDevice));
        stats[5]+=bytes;
    }
    void send(size_t n,uint64_t* stats) {
        check(cudaMemcpyAsync(gpu,host,n*sizeof(T),cudaMemcpyHostToDevice));
        stats[5]+=n*sizeof(T);
    }
    void receive(size_t n,uint64_t* stats) {
        check(cudaMemcpyAsync(host,gpu,n*sizeof(T),cudaMemcpyDeviceToHost));
        check(cudaStreamSynchronize(nullptr));
        stats[6]+=n*sizeof(T);
    }
};

struct Device::Storage {
    Buffer<Graph> graphs;
    Buffer<Line> lines;
    Buffer<unsigned char> packet;
    Buffer<double> values,cutoffs,history;
    Buffer<int> counts;
    int ng=0,nl=0;
};

Device::Device():storage(new Storage) {}
Device::~Device() { delete storage; }

Dual* Device::prepare(int n,int m,int turns) {
    auto& b=*storage;
    b.packet.grow(n*sizeof(Dual)+m*sizeof(double),true);
    b.values.grow(m*turns,true);
    values=b.values.host;
#ifndef IU_GPU_NO_PAIRS
    b.cutoffs.grow(m*turns,true);
    b.counts.grow(m*turns,true);
    b.history.grow(n*m*turns);
    cutoffs=b.cutoffs.host;
    std::fill_n(cutoffs,m*turns,0.);
#endif
    return reinterpret_cast<Dual*>(b.packet.host);
}

void Device::solve(const Graph* graphs,int ng,const Line* lines,int nl,
                   int n,int m,int turns,double x,uint64_t* stats) {
    auto& b=*storage;
    b.graphs.append(graphs,ng,b.ng,stats);
    b.lines.append(lines,nl,b.nl,stats);
    b.ng=ng;b.nl=nl;
    b.packet.send(n*sizeof(Dual)+m*sizeof(double),stats);
    tile<<<dim3(m,turns),128,n*sizeof(Span)>>>(b.graphs.gpu,b.lines.gpu,
        reinterpret_cast<Dual*>(b.packet.gpu),n,m,x,b.values.gpu,b.history.gpu,b.counts.gpu);
    check(cudaGetLastError());
    b.values.receive(m*turns,stats);
}
uint64_t Device::pairs(int n,int count,uint64_t* stats) {
    auto& b=*storage;
    b.cutoffs.send(count,stats);
    count_until<<<(count+127)/128,128>>>(b.history.gpu,b.counts.gpu,b.cutoffs.gpu,n,count);
    check(cudaGetLastError());
    b.counts.receive(count,stats);
    uint64_t total=0;
    for (int j=0;j<count;++j) total+=b.counts.host[j];
    return total;
}
} // namespace iu4c
