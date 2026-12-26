// Included in pilot.cu only with --paired. Never combine distinct placed items.
struct Dual {
    double x,y,first,last,hh;
    int2 ids[2];
};
struct Span { double first,last,lo,hi; };

// One block per y and direction. The costly profile reads can be speculative:
// all intervals depend only on obstacle geometry, orientation and y. Lane zero
// consumes them in native order, reusing consumed slots for pending intervals.
__global__ void tiled_scan(const Graph* graphs,const Line* lines,const Dual* obstacles,
                           int n,int m,double x,double* output) {
    extern __shared__ Span spans[];
    int row=blockIdx.x,turn=blockIdx.y;
    double y=reinterpret_cast<const double*>(obstacles+n)[row];
    for (int j=threadIdx.x;j<n;j+=blockDim.x) {
        const auto& o=obstacles[j];
        double d=y-o.y;
        Span s{o.first,o.last,0.,0.};
        if (o.last<=x+EPS || fabs(d)>=o.hh-EPS) {
            s.last=x; // Always skipped since the frontier can only increase.
        } else {
            int2 ids=o.ids[turn];
            s.hi=o.x+graphs[ids.x].at(lines,d);
            s.lo=o.x-graphs[ids.y].at(lines,-d);
        }
        spans[j]=s;
    }
    __syncthreads();
    if (threadIdx.x!=0) return;
    int size=0;
    for (int j=0;j<n;++j) {
        Span s=spans[j];
        if (s.first>=x-EPS) break;
        if (s.last<=x+EPS || s.hi<=x+EPS) continue;
        if (s.lo>=x-EPS) {
            spans[size++]=s; // size <= j before increment
            continue;
        }
        x=s.hi;
        for (int k=0;k<size;) {
            Span p=spans[k];
            if (p.lo>=x-EPS) { ++k; continue; }
            spans[k]=spans[--size];
            if (p.hi>x+EPS) { x=p.hi; k=0; }
        }
    }
    output[turn*m+row]=x;
}

struct Paired {
    Gpu& g;
    Replay& r;
    Insertion& insert;
    vector<Choice> refined;
    int placements=0,twins=0,max_bytes=0;
    size_t bytes=0;

    static int payload_size(const PilotBatch& b) {
        return int(sizeof(Dual)*b.obs.size()+sizeof(double)*b.ys.size());
    }
    Paired(Gpu& gpu,Insertion& ins):g(gpu),r(gpu.r),insert(ins),refined(pilot_trace.size()) {
        for (size_t k=0;k<pilot_trace.size();) {
            const auto& a=pilot_trace[k];
            if (a.turn!=0 || a.cost!=INF || k+a.directions>pilot_trace.size())
                throw std::runtime_error("Incomplete placement trace");
            if (a.obs.size()*sizeof(Span)>48*1024)
                throw std::runtime_error("More than 48 KiB shared memory required per block");
            if (a.directions==2) {
                const auto& b=pilot_trace[k+1];
                if (b.turn!=1 || b.directions!=2 || (a.shape^1)!=b.shape ||
                    a.ys!=b.ys || a.x!=b.x || a.obs.size()!=b.obs.size() ||
                    a.refined_cost!=b.cost || a.refined.p.x!=b.best.p.x ||
                    a.refined.p.y!=b.best.p.y || a.refined.id!=b.best.id)
                    throw std::runtime_error("Mismatched orientation pair");
                for (size_t j=0;j<a.obs.size();++j) {
                    const auto& u=a.obs[j];
                    const auto& v=b.obs[j];
                    if (u.x!=v.x || u.y!=v.y || u.first!=v.first || u.last!=v.last || u.hh!=v.hh)
                        throw std::runtime_error("Orientation obstacle geometry differs");
                }
                ++twins;
            }
            max_bytes=std::max(max_bytes,payload_size(a));
            bytes+=payload_size(a);
            ++placements;
            k+=a.directions;
        }
    }
    void tiled(int k,int turns,Pinned<unsigned char>& packet) {
        const auto& a=pilot_trace[k];
        const auto& b=pilot_trace[k+turns-1];
        int n=int(a.obs.size()),m=int(a.ys.size());
        auto ids=[&](Band band) {
            return make_int2(r.cat.ids.at(band.right),r.cat.ids.at(band.left));
        };
        auto* buf=reinterpret_cast<Dual*>(packet.host);
        for (int j=0;j<n;++j) {
            const auto& o=a.obs[j];
            int2 first=ids(o.band);
            buf[j]={o.x,o.y,o.first,o.last,o.hh,{first,turns==2?ids(b.obs[j].band):first}};
        }
        std::copy(a.ys.begin(),a.ys.end(),reinterpret_cast<double*>(buf+n));
        packet.send(0,payload_size(a));
        int offset=r.index[k].q;
        tiled_scan<<<dim3(m,turns),128,n*sizeof(Span)>>>(
            g.graphs.ptr,g.lines.ptr,reinterpret_cast<const Dual*>(packet.ptr),
            n,m,a.x,g.out.ptr+offset);
        check(cudaGetLastError());
        g.receive(offset,m*turns);
        check(cudaStreamSynchronize(nullptr));
    }
    Choice refine(const PilotBatch& b,Choice best) {
        if (best.id!=b.shape || !std::isfinite(best.cost)) return best;
        auto probe=[&](double y) {
            double p=b.penalty(y);
            if (best.cost<=b.x+p+EPS) return;
            double x=insert.free_x(b.x,y,best.cost-p);
            if (x+p<best.cost-EPS) best={x+p,x,y,b.shape};
        };
        for (double stride=b.step*0.5;stride>0.02;stride*=0.5) {
            double y=best.y;
            probe(std::max(b.min_y,y-stride));
            probe(std::min(b.max_y,y+stride));
        }
        return best;
    }
    enum Mode { CPU, SERIAL_PAIR, TILED_SINGLE, TILED_PAIR, COUNT };
    struct Sample { double total,dispatch; };
    Sample run(Mode mode,Pinned<unsigned char>& packet) {
        double dispatch=0.;
        auto t=Clock::now();
        for (int i=0;i<int(pilot_trace.size());) {
            auto& a=pilot_trace[i];
            int end=i+a.directions;
            Choice best{a.cost,a.best.p.x,a.best.p.y,a.best.id};
            if (mode==SERIAL_PAIR || mode==TILED_PAIR) {
                auto start=Clock::now();
                if (mode==SERIAL_PAIR) g.dispatch(i,end);
                else tiled(i,a.directions,packet);
                dispatch+=elapsed(start);
            }
            for (int k=i;k<end;++k) {
                auto& b=pilot_trace[k];
                if (mode==TILED_SINGLE) {
                    auto start=Clock::now();
                    tiled(k,1,packet);
                    dispatch+=elapsed(start);
                }
                b.obs.swap(insert.obs);
                // Carry the real, newly refined incumbent into direction two.
                if (mode==CPU)
                    best=fold(b,best,[&](int j,double cutoff){
                        return insert.free_x(b.x,b.ys[j],cutoff);
                    });
                else
                    best=fold(b,best,[&](int j,double){return g.out.host[r.index[k].q+j];});
                r.choices[k]=best;
                best=refine(b,best);
                refined[k]=best;
                b.obs.swap(insert.obs);
            }
            i=end;
        }
        double total=elapsed(t);
        verify(r.choices);
        if (mode!=CPU) g.verify_output();
        for (size_t k=0;k<refined.size();++k) {
            const auto& b=pilot_trace[k];
            Choice v=refined[k];
            if (v.id!=b.refined.id || v.cost!=b.refined_cost ||
                v.x!=b.refined.p.x || v.y!=b.refined.p.y || !std::isfinite(v.cost))
                throw std::runtime_error("Refinement mismatch at batch "+std::to_string(k));
        }
        return {total,dispatch};
    }
    void benchmark(int repeats) {
        auto t=Clock::now();
        Pinned<unsigned char> packet(max_bytes);
        double alloc=elapsed(t);
        vector<double> total[COUNT],dispatch[COUNT];
        for (int it=-1;it<repeats;++it) {
            for (int j=0;j<COUNT;++j) {
                Mode mode=Mode((j+it+COUNT)%COUNT);
                auto sample=run(mode,packet);
                if (it<0) continue;
                total[mode].push_back(sample.total);
                dispatch[mode].push_back(sample.dispatch);
            }
        }
        std::cout << ",\"placements\":" << placements << ",\"two_turns\":" << twins
                  << ",\"paired_exact\":true,\"packet_alloc_ms\":" << alloc
                  << ",\"tiled_pair_h2d_bytes\":" << bytes
                  << ",\"cpu_place_ms\":" << median(total[CPU])
                  << ",\"gpu_pair_ms\":" << median(total[SERIAL_PAIR])
                  << ",\"gpu_tiled_orientation_ms\":" << median(total[TILED_SINGLE])
                  << ",\"gpu_tiled_ms\":" << median(total[TILED_PAIR])
                  << ",\"pair_dispatch_ms\":" << median(dispatch[SERIAL_PAIR])
                  << ",\"tiled_orientation_dispatch_ms\":" << median(dispatch[TILED_SINGLE])
                  << ",\"tiled_dispatch_ms\":" << median(dispatch[TILED_PAIR]);
    }
};
