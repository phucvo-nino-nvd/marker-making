    // Included only in the private replay copy of Profile. Find a lower
    // bound on the actual f64 interpolation, not just min(x0, x1). A jump,
    // a slightly different slope or a bin rounding up must remain safe.
    double x_floor = -INF;
    void prepare_floor() {
        if (!std::isfinite(half) || !std::isfinite(scale)) return;
        double floor=INF;
        const double pad=half*1e-7;
        for (unsigned i=0; i<segments.size(); ++i) {
            const auto& s=segments[i];
            // index(y) is nondecreasing: first[] never decreases, and
            // segments skipped for a smaller y will still be skipped.
            // Certify each proposed bracket with index() itself. If the
            // segment can extend beyond it, use the full domain on that side.
            double lo=std::max(-half,s.lo-pad);
            double hi=std::min(half,s.hi+pad);
            if (lo>-half && index(lo)>=i) lo=-half;
            if (hi< half && index(hi)<=i) hi= half;
            if (!(lo<=hi)) return;
            // s.x is monotone for fixed finite slope, even when rounded.
            double bound=s.x(s.slope<0. ? hi : lo);
            if (!std::isfinite(bound)) return;
            floor=std::min(floor,bound);
        }
        x_floor=floor;
    }
