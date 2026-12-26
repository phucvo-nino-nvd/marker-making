    // Compiled into the private copy of Insertion only. No RNG consumption.
    Placed accelerated(const Layout& a,const vector<int>& ids,const Placed& b,
                       bool free_turn,int levels,double weight,bool top,double step) {
        auto& table=search.table;
        if (!table.gpu) table.gpu=std::make_unique<Gpu4C>();
        auto& cache=*table.gpu;
        auto& device=cache.device;
        auto* stats=table.gpu_stats.data();
        int n=int(ids.size()),m=levels+1+int(events.size()),turns=1+int(free_turn);
        auto* packet=device.prepare(n,m,turns);
        V h=b.half;
        double W=search.W;
        for (int t=0;t<turns;++t) {
            for (int k=0;k<n;++k) {
                const auto& o=a[ids[k]];
                auto& dest=packet[k];
                if (!t) dest={o.p.x,o.p.y,o.p.x-o.half.x-h.x,o.p.x+o.half.x+h.x,
                              o.half.y+h.y,{},{}};
                auto band=table.get(o.id,b.id^t);
                dest.right[t]=cache.graph(band.right);
                dest.left[t]=cache.graph(band.left);
            }
        }
        stats[4]=cache.graphs.size();
        auto* ys=reinterpret_cast<double*>(packet+n);
        for (int i=0;i<=levels;++i) ys[i]=top ? W-h.y-step*i : h.y+step*i;
        std::copy(events.begin(),events.end(),ys+levels+1);
        device.solve(cache.graphs.data(),int(cache.graphs.size()),cache.lines.data(),
                     int(cache.lines.size()),n,m,turns,h.x,stats);
        Placed best=b;
        double cost=INF;
        for (int t=0;t<turns;++t) {
            int shape=b.id^t;
            auto probe=[&](double y,int q) {
                double penalty=weight*(top? W-h.y-y : y-h.y);
                if (cost<=h.x+penalty+EPS) return;
                double x;
                if (q<0) x=free_in(scanline(y),h.x,y,cost-penalty);
                else {
                    ++search.probes;
#ifndef IU_GPU_NO_PAIRS
                    device.cutoffs[q]=cost-penalty;
#endif
                    x=device.values[q];
                    if (!std::isfinite(x) || x<h.x)
                        throw std::runtime_error("Invalid GPU frontier");
                    // x is the unlimited frontier. Once the native scan would
                    // have stopped, the candidate cannot improve its incumbent.
                    if (x>=cost-penalty) return;
                }
                if (x+penalty<cost-EPS) {
                    cost=x+penalty;
                    best={{x,y},h,shape};
                }
            };
            for (int j=0;j<m;++j) probe(ys[j],t*m+j);
            if (best.id==shape && std::isfinite(cost)) {
                prepare(a,ids,h,shape);
                for (double stride=step*0.5;stride>0.02;stride*=0.5) {
                    double y=best.p.y;
                    probe(std::max(h.y,y-stride),-1);
                    probe(std::min(W-h.y,y+stride),-1);
                }
            }
        }
#ifndef IU_GPU_NO_PAIRS
        search.pairs+=device.pairs(n,m*turns,stats);
#endif
        return best;
    }

    bool try_accelerated(const Layout& a,const vector<int>& ids,const Placed& b,
                         bool free_turn,int levels,double weight,bool top,double step,Placed& result) {
        auto& table=search.table;
        auto& stats=table.gpu_stats;
        ++stats[0];
        if (table.gpu_failed || search.n<IU_GPU_MIN_ITEMS || ids.empty() || ids.size()>1536 ||
            levels<1 || levels>1024 || search.W>1e6 || b.half.x>1e6) {
            ++stats[2];
            return false;
        }
        const auto probes=search.probes,pairs=search.pairs;
        auto start=Clock::now();
        bool ok=false;
        try {
            result=accelerated(a,ids,b,free_turn,levels,weight,top,step);
            ++stats[1];
            ok=true;
        } catch (...) {
            // Retry the full placement on CPU. No layout mutation has occurred.
            search.probes=probes;
            search.pairs=pairs;
            table.gpu_failed=true;
            table.gpu.reset();
            ++stats[2];
            ++stats[3];
        }
        stats[7]+=std::chrono::duration_cast<std::chrono::microseconds>(Clock::now()-start).count();
        return ok;
    }
