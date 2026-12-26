// Included inside namespace iu, after Obstacle in the temporary place.hpp.
struct PilotBatch {
    vector<Obstacle> obs;
    vector<double> ys;
    double x, edge, weight;
    bool top;
    int shape;
    double cost, final_cost;
    Placed best, winner;
    int turn, directions;
    double step, min_y, max_y, refined_cost;
    Placed refined;

    void finish(double value, Placed chosen) {
        final_cost = value;
        winner = chosen;
    }
    void after_refine(double value, Placed chosen) {
        refined_cost = value;
        refined = chosen;
    }
    double penalty(double y) const { return weight * (top ? edge-y : y-edge); }
};

inline vector<PilotBatch> pilot_trace;
inline size_t pilot_cells = 0;
inline bool pilot_truncated = false;

inline PilotBatch* pilot_begin(const vector<Obstacle>& obs, const vector<double>& events,
        V h, double W, int levels, double weight, bool top, int shape, double cost, Placed best,
        bool free_turn, int turn) {
    if (obs.empty()) return nullptr;
    size_t cells = obs.size() * (levels+1 + events.size());
    // Bound the pending-interval scratch arena to 256 MiB. Keep a contiguous prefix.
    size_t reserve = 1;
#ifdef PILOT_PAIRED
    if (free_turn && turn==0) reserve = 2;  // never end the trace mid-placement
#endif
    if (pilot_truncated || pilot_trace.size()+reserve > 512 || pilot_cells+reserve*cells > (1u<<24)) {
        pilot_truncated = true;
        return nullptr;
    }
    pilot_cells += cells;
    pilot_trace.emplace_back();
    auto& b = pilot_trace.back();
    b.obs = obs;
    b.x = h.x;
    b.edge = top ? W-h.y : h.y;
    b.weight = weight;
    b.top = top;
    b.shape = shape;
    b.cost = cost;
    b.best = best;
    double step = std::max(0., W-2*h.y)/levels;
    b.turn = turn;
    b.directions = 1+int(free_turn);
    b.step = step;
    b.min_y = h.y;
    b.max_y = W-h.y;
    for (int i=0; i<=levels; ++i)
        b.ys.push_back(top ? W-h.y-step*i : h.y+step*i);
    b.ys.insert(b.ys.end(), events.begin(), events.end());
    return &b;
}
