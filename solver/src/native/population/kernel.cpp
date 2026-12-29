#include "../place.hpp"
#include <climits>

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

inline int offset(Grid g, int prior, int next, int shift) {
    return (prior*g.forms+next)*(4*g.rows)+g.rows+shift;
}

// The boxes, not the exclusion intervals, are ordered by left edge. Jump
// across each blocking interval and revisit any pending intervals crossed.
inline int leftmost(Grid g, const Placed* prior, int count, int id,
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

inline Key key(int x, int pitch, int row, int top, int turn) {
    int side=pitch>=0 ? row : top-row;
    int score=x+(pitch>=0 ? pitch : -pitch)*side;
    return (Key(score)<<16) | ((side<<1)|turn);
}

inline Placed decode(Key best, int top, int pitch, int id, int width) {
    int side=int((best&65535u)>>1);
    int row=pitch>=0 ? side : top-side;
    int x=int(best>>16)-(pitch>=0 ? pitch : -pitch)*side;
    return {x,x+width,row,id^int(best&1)};
}
} // namespace pop

namespace pop {
using namespace iu;

struct Table {
    Tables& native;
    int forms, rows;
    vector<Box> boxes;
    vector<int> bands;
    vector<unsigned char> ready;
    int profiles=0;
    explicit Table(Tables& src, int r)
        : native(src), forms(int(src.shapes[0].size())), rows(r) {
        if (r<32 || r>MAX_ROWS || r%32 || forms<2 || forms>256 ||
            src.W>20000 || int64_t(forms)*forms*r>(1<<24))
            throw std::invalid_argument("population table bounds");
        for (const auto& p:src.shapes[0]) {
            V h=p.half;
            if (2*h.x>50000 || 2*h.y>src.W+1e-9)
                throw std::invalid_argument("unsupported piece");
            boxes.push_back({int(std::ceil(2*h.x*SCALE)),
                             std::max(1,int(std::ceil(2*h.y*r/src.W-1e-10)))});
        }
        bands.resize(size_t(forms)*forms*4*r);
        ready.resize(size_t(forms)*forms);
    }
    Grid grid() const { return {forms,rows,boxes.data(),bands.data()}; }

    // Populate only forms present in this mix. Keep profiles and grid entries
    // across changes of multiplicities and across interrupted calls.
    bool prepare(int n, const int* ids, const int* angles, double seconds) {
        auto start=Clock::now();
        vector<int> active;
        vector<unsigned char> seen(forms);
        int64_t length=0;
        for (int i=0;i<n;++i) {
            if (ids[i]<0 || ids[i]>=forms/2 || angles[i]<-1 || angles[i]>1)
                throw std::invalid_argument("form");
            length+=boxes[2*ids[i]].width;
            for (int t=0;t<=1;++t) {
                if (angles[i]>=0 && angles[i]!=t) continue;
                int id=2*ids[i]+t;
                if (!seen[id]) active.push_back(id);
                seen[id]=1;
            }
        }
        if (length>INT_MAX/2) throw std::invalid_argument("marker length");
        const auto& shapes=native.shapes[0];
        for (int i:active) for (int j:active) {
            if (ready[i*forms+j]) continue;
            if ((profiles&31)==0 && seconds>=0 &&
                std::chrono::duration<double>(Clock::now()-start).count()>=seconds)
                return false;
            Band f=native.get(i,j);
            V a=shapes[i].half,b=shapes[j].half;
            int* low=bands.data()+offset(grid(),i,j,0);
            for (int d=1-boxes[j].height; d<boxes[i].height; ++d) {
                double dy=double(d)*native.W/rows+b.y-a.y;
                if (std::abs(dy)>=a.y+b.y-1e-9) continue;
                // Once the bounding boxes touch or separate, overlap is
                // impossible. Do not add an extra unit at exact box contacts.
                int lo=int(std::floor((f.lo(dy)+a.x-b.x)*SCALE-1e-5));
                int hi=int(std::ceil((f.hi(dy)+a.x-b.x)*SCALE+1e-5));
                low[d]=std::max(lo,-boxes[j].width);
                low[d+2*rows]=std::min(hi,boxes[i].width);
            }
            ready[i*forms+j]=1;
            ++profiles;
        }
        return true;
    }
};

// One sweep across all candidate y locations per active obstacle. Each jump
// crosses only blocked positions. A row reaching an earlier dormant interval
// needs a scalar recheck, starting at this proven lower bound.
inline Key evaluate(Grid g, const Placed* prior, int count, int id, int pitch, int turn) {
    const Box f=g.box[id];
    const int top=g.rows-f.height;
    alignas(64) int x[MAX_ROWS], frontier[MAX_ROWS];
    std::fill_n(x,top+1,0);
    std::fill_n(frontier,top+1,INT_MAX);
    for (int i=0;i<count;++i) {
        Placed q=prior[i];
        int start=std::max(0,q.row+1-f.height);
        int end=std::min(top+1,q.row+g.box[q.id].height);
        const int* low=g.bands+offset(g,q.id,id,-q.row);
        const int* high=low+2*g.rows;
        for (int r=start;r<end;++r) {
            int lo=low[r]+q.left;
            int hi=high[r]+q.left;
            int a=x[r];
            frontier[r]=std::min(frontier[r], a<=lo ? lo : INT_MAX);
            x[r]=a>lo ? std::max(a,hi) : a;
        }
    }
    Key best=~Key(0);
    for (int r=0;r<=top;++r) {
        int u=x[r];
        if (u>frontier[r]) u=leftmost(g,prior,count,id,r,f.width,u);
        best=std::min(best,key(u,pitch,r,top,turn));
    }
    return best;
}

bool fill(Grid g, Batch b, int lane, int kept) {
    Placed prior[MAX_ITEMS];
    int pitch=b.pitch[lane];
    for (int k=0;k<b.n;++k) {
        int code=b.order[lane*b.n+k], item=code>>2;
        int id=2*b.ids[item]+(code&1);
        Box f=g.box[id];
        int* dst=b.poses+2*(lane*b.n+item);
        if (k<kept) {
            int x=dst[0], r=dst[1]>>1;
            if ((k && x<prior[k-1].left) || x<0 || x>INT_MAX/4 ||
                r<0 || r+f.height>g.rows || (dst[1]&1)!=(id&1))
                return false;
            prior[k]={x,x+f.width,r,id};
            continue;
        }
        Key best=evaluate(g,prior,k,id,pitch,0);
        if (code&2) best=std::min(best,evaluate(g,prior,k,id^1,pitch,1));
        Placed q=decode(best,g.rows-f.height,pitch,id,f.width);
        int j=k;
        while (j && prior[j-1].left>q.left) {
            prior[j]=prior[j-1];
            --j;
        }
        prior[j]=q;
        dst[0]=q.left;
        dst[1]=(q.row<<1)|(q.id&1);
    }
    return true;
}
} // namespace pop

extern "C" {
void* pop_create(void* native,int rows) {
    if (!native) return nullptr;
    try { return new pop::Table(*static_cast<iu::Tables*>(native),rows); }
    catch (...) { return nullptr; }
}
void pop_destroy(void* p) { delete static_cast<pop::Table*>(p); }
int pop_prepare(void* p,int n,const int* ids,const int* angles,double seconds) {
    try {
        if (!p || n<1 || n>pop::MAX_ITEMS) return -1;
        auto table=static_cast<pop::Table*>(p);
        return table->prepare(n,ids,angles,seconds) ? table->profiles : 0;
    } catch (...) { return -1; }
}
}

extern "C" int repair_batch(void* raw,int n,int count,int both,const int* ids,
                    const int* order,const int* pitch,int* poses,const int* frozen) {
    using namespace pop;
    if (!raw || !ids || !order || !pitch || !poses || !frozen || n<1 || n>MAX_ITEMS || count<1 || count>4096) return -1;
    auto* table=static_cast<Table*>(raw);
    Grid g=table->grid();
    Batch b{n,count,both,ids,order,pitch,poses};
    int64_t bound=0;
    for (int j=0;j<n;++j) {
        if (ids[j]<0 || ids[j]>=g.forms/2) return -1;
        bound+=g.box[2*ids[j]].width;
    }
    if (bound>INT_MAX/4) return -1;
    int seen[MAX_ITEMS]{};
    for (int lane=0;lane<count;++lane) {
        if (frozen[lane]<0 || frozen[lane]>n ||
            pitch[lane]<-1000000 || pitch[lane]>1000000) return -1;
        for (int i=0;i<n;++i) {
            int code=order[lane*n+i];
            if (code<0 || code>=4*n || (!both && (code&2)) || seen[code>>2]==lane+1)
                return -1;
            seen[code>>2]=lane+1;
        }
        if (!fill(g,b,lane,frozen[lane])) return -1;
    }
    return 1;
}
