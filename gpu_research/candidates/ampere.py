"""Extra operation-level variants. Source is pinned and checked in generate.py."""

def replace(s, old, new):
    if s.count(old)!=1:
        raise ValueError("expected one occurrence: "+old[:72])
    return s.replace(old,new)

def gaps(s, tail=True):
    # launch.cpp bounds rows <= 2048 and verifies disjoint section dy.
    # Refresh on entry to every fill_slots launch and after each affected split.
    declarations = """    __shared__ int count_cache[2048];\n"""
    if tail:
        declarations += """    __shared__ unsigned tail_cache[2048];
    __shared__ int prev_cache[2048];
"""
    def refresh(idx):
        code=f"int n = counts[{idx}]; count_cache[{idx}] = n;"
        if tail:
            code+=f"""
            Interval last = n ? gaps[(n-1)*p.rows+{idx}] : Interval{{0,0}};
            tail_cache[{idx}] = unsigned(last.l) | (unsigned(last.r)<<16);
            prev_cache[{idx}] = n>1 ? int(gaps[(n-2)*p.rows+{idx}].r) : -1;"""
        return code
    s=replace(s,"    __shared__ Key choices",declarations+"""    for (int row=t; row<p.rows; row+=threads) {
        """+refresh("row")+"""
    }
    __syncthreads();
    __shared__ Key choices""")
    s=replace(s,"            if (!ok)\n", "            "+refresh("u")+"\n            if (!ok)\n")
    if tail:
        s=replace(s,"int count, Section s, int x) {","int count, unsigned packed, int previous, Section s, int x) {")
        s=replace(s,"Interval a = base[stride * (count - 1)];",
                    "Interval a = {uint16_t(packed), uint16_t(packed >> 16)};")
        s=replace(s,"count == 1 || base[stride * (count - 2)].r < end","count == 1 || previous < end")
    old="start_at(gaps + u, p.rows, counts[u], "
    assert s.count(old)==3
    return s.replace(old,"start_at(gaps + u, p.rows, count_cache[u], "+("tail_cache[u], prev_cache[u], " if tail else ""))

def inactive(s):
    # All lanes must still participate if any sample exceeds the threshold.
    # Inactive guided pairs still update the pressure scalar in thread 0.
    return replace(s, "    for (int shift = 16;", """    if (__any_sync(0xffffffffu, worst > (guided ? -0.6f : 0.f)))
    for (int shift = 16;""")
