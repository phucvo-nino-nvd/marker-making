#pragma once

// The horizontal coordinate uses conservative sub-millimetre bounds. A
// candidate y is an integer multiple of fabric_width / rows. Reconstruct
// output using original vertices, never quantized vertices.
namespace pop {
constexpr int SCALE = 2048, MAX_ITEMS = 768, MAX_ROWS = 512;
using Key = unsigned long long;
struct Box { int width, height; };
struct Placed { int left, right, row, id; };
struct Grid {
    int forms, rows;
    const Box* box;
    // Each ordered pair has 2*rows lower, then 2*rows upper exclusion limits.
    const int* bands;
};
struct Batch {
    int n, count, both;
    const int *ids, *order, *pitch;
    int* poses;
};
using Launch = int (*)(void*, Grid, Batch);

#ifdef __CUDACC__
#define IU_GRID_HD __host__ __device__ __forceinline__
#else
#define IU_GRID_HD inline
#endif

IU_GRID_HD int offset(Grid g, int prior, int next, int shift) {
    return (prior*g.forms+next)*(4*g.rows)+g.rows+shift;
}

// The boxes, not the exclusion intervals, are ordered by left edge. Jump
// across each blocking interval and revisit any pending intervals crossed.
IU_GRID_HD int leftmost(Grid g, const Placed* prior, int count, int id,
                       int row, int width, int x=0) {
    int restart=count, frontier=0x7fffffff;
    for (int i=0; i<count;) {
        Placed q=prior[i++];
        if (x+width<=q.left) break;
        if (x>=q.right) continue;
        int k=offset(g,q.id,id,row-q.row);
        int high=q.left+g.bands[k+2*g.rows];
        if (x>=high) continue;
        int low=q.left+g.bands[k];
        if (x<=low) {
            if (frontier>low) frontier=low;
            if (restart>=i) restart=i-1;
        } else {
            x=high;
            if (x>frontier) {
                i=restart;
                restart=count;
                frontier=0x7fffffff;
            }
        }
    }
    return x;
}

IU_GRID_HD Key key(int x, int pitch, int row, int top, int turn) {
    int side=pitch>=0 ? row : top-row;
    int score=x+(pitch>=0 ? pitch : -pitch)*side;
    return (Key(score)<<16) | ((side<<1)|turn);
}

IU_GRID_HD Placed decode(Key best, int top, int pitch, int id, int width) {
    int side=int((best&65535u)>>1);
    int row=pitch>=0 ? side : top-side;
    int x=int(best>>16)-(pitch>=0 ? pitch : -pitch)*side;
    return {x,x+width,row,id^int(best&1)};
}
#undef IU_GRID_HD
} // namespace pop
