// Included inside namespace iu. Profile addresses remain valid for the lifetime
// of a Tables object. Never reuse the map across orders.
struct Gpu4C {
    std::unordered_map<const Profile*,int> ids;
    vector<iu4c::Graph> graphs;
    vector<iu4c::Line> lines;
    iu4c::Device device;

    int graph(const Profile* p) {
        auto hit=ids.find(p);
        if (hit!=ids.end()) return hit->second;
        static_assert(Profile::BINS==64 && EPS==1e-8);
        if (graphs.size()>=131072 || lines.size()+p->segments.size()>(1u<<23))
            throw std::length_error("GPU profile cache limit");
        iu4c::Graph g{};
        g.half=p->half;g.scale=p->scale;
        g.begin=int(lines.size());
        for (const auto& s:p->segments) lines.push_back({s.lo,s.hi,s.x0,s.slope});
        g.end=int(lines.size());
        // Reconstruct wide indices also when IU_C_PACK stores the 255 sentinel.
        int j=0;
        for (int k=0;k<64;++k) {
            double cut=k/g.scale-g.half;
            while (g.begin+j+1<g.end && lines[g.begin+j].hi<cut) ++j;
            g.first[k]=j;
        }
        int id=int(graphs.size());
        graphs.push_back(g);
        ids.emplace(p,id);
        return id;
    }
};
