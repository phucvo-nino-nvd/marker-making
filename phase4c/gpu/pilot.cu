// Private replay executable. The solver neither loads nor links this code.
#include <cuda_runtime.h>
#include <iomanip>
#include <iostream>
#include <string>
#include "improve.hpp"

namespace {
using namespace iu;

void check(cudaError_t code) {
    if (code != cudaSuccess) throw std::runtime_error(cudaGetErrorString(code));
}
double elapsed(Clock::time_point t) {
    return std::chrono::duration<double,std::milli>(Clock::now()-t).count();
}
template<class T> struct Device {
    T* ptr = nullptr;
    explicit Device(size_t n) { check(cudaMalloc(&ptr, n*sizeof(T))); }
    ~Device() { cudaFree(ptr); }
    Device(const Device&) = delete;
    void upload(const vector<T>& src) {
        check(cudaMemcpy(ptr,src.data(),src.size()*sizeof(T),cudaMemcpyHostToDevice));
    }
};
template<class T> struct Pinned : Device<T> {
    T* host = nullptr;
    explicit Pinned(size_t n):Device<T>(n) { check(cudaMallocHost(&host,n*sizeof(T))); }
    ~Pinned() { cudaFreeHost(host); }
    void send(int first,int count) {
        check(cudaMemcpyAsync(this->ptr+first,host+first,count*sizeof(T),cudaMemcpyHostToDevice));
    }
};

struct Line { double lo, hi, x0, slope; };
struct Graph {
    double half, scale;
    unsigned begin, last, first[Profile::BINS];
    __device__ double at(const Line* lines,double y) const {
        int bin = int((y+half)*scale);
        bin = bin<0 ? 0 : (bin>=Profile::BINS ? Profile::BINS-1 : bin);
        unsigned i = begin+first[bin];
        while (i<last && lines[i].hi<=y) ++i;
        return lines[i].x0 + (y-lines[i].lo)*lines[i].slope;
    }
};
struct Packed {
    double x,y,first,last,hh;
    int right,left;
};
struct Probe {
    double x,y;
    int offset,n,slot,stride;
};

// Parallel across independent y values, sequential within a probe. Identical
// pending-list removal order to Insertion::free_x. No adaptive cutoff on GPU.
__global__ void scan(const Graph* graphs,const Line* lines,const Packed* obs,
                     const Probe* queries,int count,double2* scratch,double* out) {
    int i = blockIdx.x*blockDim.x+threadIdx.x;
    if (i>=count) return;
    Probe q = queries[i];
    double x = q.x;
    double2* pending = scratch+q.slot;
    int size = 0;
    for (int j=0;j<q.n;++j) {
        const Packed& o = obs[q.offset+j];
        if (o.first>=x-EPS) break;
        double d = q.y-o.y;
        if (o.last<=x+EPS || fabs(d)>=o.hh-EPS) continue;
        double hi = o.x+graphs[o.right].at(lines,d);
        if (hi<=x+EPS) continue;
        double lo = o.x-graphs[o.left].at(lines,-d);
        if (lo>=x-EPS) {
            pending[(size++)*q.stride] = make_double2(lo,hi);
            continue;
        }
        x = hi;
        for (int k=0;k<size;) {
            double2 pair = pending[k*q.stride];
            if (pair.x>=x-EPS) { ++k; continue; }
            pending[k*q.stride] = pending[(--size)*q.stride];
            if (pair.y>x+EPS) { x=pair.y; k=0; }
        }
    }
    out[i] = x;
}

struct CatalogueCopy {
    std::unordered_map<const Profile*, int> ids;
    vector<Graph> graphs;
    vector<Line> lines;
    void add(const Profile* p) {
        if (!ids.emplace(p,int(graphs.size())).second) return;
        Graph g{};
        g.half=p->half;
        g.scale=p->scale;
        g.begin=unsigned(lines.size());
        for (const auto& s:p->segments) lines.push_back({s.lo,s.hi,s.x0,s.slope});
        g.last=unsigned(lines.size()-1);
        std::copy(p->first.begin(),p->first.end(),g.first);
        graphs.push_back(g);
    }
};

struct Choice { double cost,x,y; int id; };
// Apply the original host-side skip, order, and tie rule. In the native path,
// each new incumbent also reduces the next probe's cutoff.
template<class Fn> Choice fold(const PilotBatch& b,Choice best,Fn query) {
    for (int j=0;j<int(b.ys.size());++j) {
        double y=b.ys[j], p=b.penalty(y);
        if (best.cost<=b.x+p+EPS) continue;
        double x=query(j,best.cost-p);
        if (x+p<best.cost-EPS) best={x+p,x,y,b.shape};
    }
    return best;
}
template<class Fn> Choice select_best(const PilotBatch& b,Fn query) {
    return fold(b,{b.cost,b.best.p.x,b.best.p.y,b.best.id},query);
}
void verify(const vector<Choice>& choices) {
    for (size_t k=0;k<choices.size();++k) {
        const auto& b=pilot_trace[k];
        Choice c=choices[k];
        if (c.cost!=b.final_cost || c.id!=b.winner.id ||
            c.x!=b.winner.p.x || c.y!=b.winner.p.y || !std::isfinite(c.cost))
            throw std::runtime_error("Native winner mismatch at batch "+std::to_string(k));
    }
}

struct Slice { int q,o,s; };
struct Replay {
    CatalogueCopy cat;
    vector<Slice> index;
    vector<Choice> choices;
    vector<double> reference;
    int nq=0,no=0;
    Replay() {
        int slot=0;
        for (const auto& b:pilot_trace) {
            index.push_back({nq,no,slot});
            nq+=int(b.ys.size());
            no+=int(b.obs.size());
            slot+=int(b.ys.size()*b.obs.size());
            for (const auto& ob:b.obs) {
                cat.add(ob.band.right);
                cat.add(ob.band.left);
            }
        }
        index.push_back({nq,no,slot});
        choices.resize(pilot_trace.size());
        reference.resize(nq);
    }
    double cpu(Insertion& insert,bool adaptive) {
        auto t=Clock::now();
        for (size_t k=0;k<pilot_trace.size();++k) {
            auto& b=pilot_trace[k];
            b.obs.swap(insert.obs);
            if (adaptive) {
                choices[k]=select_best(b,[&](int j,double cutoff){
                    return insert.free_x(b.x,b.ys[j],cutoff);
                });
            } else {
                double* dst=reference.data()+index[k].q;
                for (int j=0;j<int(b.ys.size());++j)
                    dst[j]=insert.free_x(b.x,b.ys[j],INF);
                choices[k]=select_best(b,[&](int j,double){return dst[j];});
            }
            b.obs.swap(insert.obs);
        }
        double ms=elapsed(t);
        verify(choices);
        return ms;
    }
};

struct Gpu {
    Replay& r;
    Device<Graph> graphs;
    Device<Line> lines;
    Device<double2> scratch;
    Pinned<Packed> obs;
    Pinned<Probe> queries;
    Pinned<double> out;
    explicit Gpu(Replay& a):r(a),graphs(a.cat.graphs.size()),lines(a.cat.lines.size()),
        scratch(pilot_cells),obs(a.no),queries(a.nq),out(a.nq) {}
    void pack(int k) {
        const auto& b=pilot_trace[k];
        Slice loc=r.index[k];
        int n=int(b.obs.size()),m=int(b.ys.size());
        for (int j=0;j<n;++j) {
            const auto& o=b.obs[j];
            obs.host[loc.o+j]={o.x,o.y,o.first,o.last,o.hh,
                               r.cat.ids.at(o.band.right),r.cat.ids.at(o.band.left)};
        }
        for (int j=0;j<m;++j)
            queries.host[loc.q+j]={b.x,b.ys[j],loc.o,n,loc.s+j,m};
    }
    void send(Slice a,Slice b) {
        obs.send(a.o,b.o-a.o);
        queries.send(a.q,b.q-a.q);
    }
    void launch(int first,int n) {
        scan<<<(n+127)/128,128>>>(graphs.ptr,lines.ptr,obs.ptr,queries.ptr+first,n,
                                   scratch.ptr,out.ptr+first);
        check(cudaGetLastError());
    }
    void receive(int first,int n) {
        check(cudaMemcpyAsync(out.host+first,out.ptr+first,n*sizeof(double),cudaMemcpyDeviceToHost));
    }
    void dispatch(int i,int end) {
        for (int k=i;k<end;++k) pack(k);
        Slice a=r.index[i],b=r.index[end];
        send(a,b);
        launch(a.q,b.q-a.q);
        receive(a.q,b.q-a.q);
        check(cudaStreamSynchronize(nullptr));
    }
    void verify_output() const {
        for (int i=0;i<r.nq;++i)
            if (out.host[i]!=r.reference[i] || !std::isfinite(out.host[i]))
                throw std::runtime_error("free_x mismatch at query "+std::to_string(i));
    }
    double run(int stride) {
        auto t=Clock::now();
        for (int i=0;i<int(pilot_trace.size());i+=stride) {
            int end=std::min(int(pilot_trace.size()),i+stride);
            dispatch(i,end);
            for (int k=i;k<end;++k)
                r.choices[k]=select_best(pilot_trace[k],[&](int j,double){
                    return out.host[r.index[k].q+j];
                });
        }
        double ms=elapsed(t);
        verify(r.choices);
        verify_output();
        return ms;
    }
    // Diagnostic pass only. Host timers on the main path include packing,
    // both transfers, launch, stream sync and the ordered fold.
    void diagnostic() {
        cudaEvent_t ev[4];
        for (auto& e:ev) check(cudaEventCreate(&e));
        check(cudaEventRecord(ev[0]));
        send(r.index.front(),r.index.back());
        check(cudaEventRecord(ev[1]));
        launch(0,r.nq);
        check(cudaEventRecord(ev[2]));
        receive(0,r.nq);
        check(cudaEventRecord(ev[3]));
        check(cudaEventSynchronize(ev[3]));
        float dt[3];
        for (int i=0;i<3;++i) check(cudaEventElapsedTime(dt+i,ev[i],ev[i+1]));
        for (auto e:ev) check(cudaEventDestroy(e));
        std::cout << ",\"grouped_events_ms\":{\"h2d\":" << dt[0]
                  << ",\"kernel\":" << dt[1] << ",\"d2h\":" << dt[2] << "}";
    }
};

double median(vector<double> v) {
    std::sort(v.begin(),v.end());
    return v[v.size()/2];
}

#ifdef PILOT_PAIRED
#include "paired.cuh"
#endif

void benchmark(Search& s,int repeats) {
    auto t=Clock::now();
    Replay r;
    double setup=elapsed(t);
    Insertion insert(s);
    t=Clock::now();
    check(cudaFree(nullptr));
    cudaDeviceProp device{};
    check(cudaGetDeviceProperties(&device,0));
    double init=elapsed(t);
    t=Clock::now();
    Gpu gpu(r);
    double alloc=elapsed(t);
    t=Clock::now();
    gpu.graphs.upload(r.cat.graphs);
    gpu.lines.upload(r.cat.lines);
    check(cudaDeviceSynchronize());
    double upload=elapsed(t);
    int n=int(pilot_trace.size());
    uint64_t probes=0;
    vector<double> cpu,full,single,grouped;
    for (int i=-1;i<repeats;++i) {
        auto before=s.probes;
        double a=r.cpu(insert,true);
        probes=s.probes-before;
        double b=r.cpu(insert,false);
        double c,d;
        if (i%2) { c=gpu.run(1); d=gpu.run(n); }
        else { d=gpu.run(n); c=gpu.run(1); }
        if (i<0) continue;
        cpu.push_back(a); full.push_back(b);
        single.push_back(c); grouped.push_back(d);
    }
    std::cout << ",\"device\":\"" << device.name << "\",\"runtime\":" << CUDART_VERSION
              << ",\"queries\":" << r.nq << ",\"adaptive_probes\":" << probes
              << ",\"profiles\":" << r.cat.graphs.size()
              << ",\"profile_bytes\":" << r.cat.graphs.size()*sizeof(Graph)+r.cat.lines.size()*sizeof(Line)
              << ",\"dynamic_h2d_bytes\":" << r.no*sizeof(Packed)+r.nq*sizeof(Probe)
              << ",\"d2h_bytes\":" << r.nq*sizeof(double)
              << ",\"scratch_bytes\":" << pilot_cells*sizeof(double2)
              << ",\"replay_setup_ms\":" << setup << ",\"cuda_init_ms\":" << init
              << ",\"alloc_ms\":" << alloc << ",\"profile_h2d_ms\":" << upload
              << ",\"cpu_adaptive_ms\":" << median(cpu) << ",\"cpu_full_ms\":" << median(full)
              << ",\"gpu_orientation_ms\":" << median(single)
              << ",\"gpu_grouped_ms\":" << median(grouped)
              << ",\"exact\":true";
    gpu.diagnostic();
#ifdef PILOT_PAIRED
    Paired(gpu,insert).benchmark(repeats);
#endif
}

void run() {
    double width;
    int shapes,n,levels,repeats;
    uint64_t seed;
    std::cin.exceptions(std::ios::failbit|std::ios::badbit);
    std::cin>>width>>shapes>>n>>seed>>levels>>repeats;
    Tables tables(width);
    for (int i=0;i<shapes;++i) {
        int count;
        std::cin>>count;
        vector<double> points(2*count);
        for (auto& x:points) std::cin>>x;
        tables.add(points.data(),count);
    }
    vector<int> data(4*n);
    vector<double> poses(3*n);
    for (auto& x:data) std::cin>>x;
    for (auto& x:poses) std::cin>>x;
    Search s(tables,n,data.data(),poses.data(),seed,120.);
    Layout a=Neighborhood(s).run(s.input,levels,true);
    if (s.expired()) throw std::runtime_error("Capture exceeded 120 seconds");
    std::cout << std::setprecision(12) << std::boolalpha
              << "{\"batches\":" << pilot_trace.size() << ",\"truncated\":" << pilot_truncated
              << ",\"native_feasible\":" << (!a.empty() && s.feasible(a));
    if (pilot_trace.empty()) std::cout << ",\"skipped\":\"no captured coarse sweep\"";
    else benchmark(s,repeats);
    std::cout << "}\n";
}
} // namespace

int main() {
    try { run(); }
    catch (const std::exception& e) { std::cerr << e.what() << '\n'; return 1; }
}
