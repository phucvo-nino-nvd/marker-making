// Resonance. Branch and bound on the four-dimensional residual demand.
// See STUDY.md for the relation to cutting-stock branch and bound.
// All prices inside the search are exact integers, in units of one
// common binary fraction divided by the absolute basis determinant.
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <functional>
#include <queue>
#include <numeric>
#include <vector>

namespace {
using Clock=std::chrono::steady_clock;
using Int=__int128;
using Mix=std::array<int,4>;
using Four=std::array<int64_t,4>;
using Matrix=std::array<Four,4>;

int64_t minor3(const Matrix& a,int x,int y) {
    int u[3],v[3];
    for(int i=0;i<3;++i){u[i]=i+(i>=x);v[i]=i+(i>=y);}
    auto f=[&](int i,int j){return a[u[i]][v[j]];};
    int64_t m=0;
    for(int i=0;i<3;++i) {
        int j=(i+1)%3,k=(i+2)%3;
        m+=f(0,i)*(f(1,j)*f(2,k)-f(1,k)*f(2,j));
    }
    return ((x+y)&1)?-m:m;
}

Four times(const Matrix& b,const Mix& r) {
    Four f{};
    for(int i=0;i<4;++i) for(int j=0;j<4;++j) f[i]+=b[i][j]*r[j];
    return f;
}

constexpr Int INF=Int(1)<<124;
struct Edge { Int weight; int column; };
struct State { Int cost; Mix rem; int next,col; };
struct Mod {
    int64_t denom;
    int size;
    Four projection;
    std::vector<Int> distance;
    int residue(const Mix& x) const {
        int64_t v=0;
        for(int j=0;j<4;++j) v+=x[j]*projection[j];
        return int((v%size+size)%size);
    }

    bool build(Four f,int64_t det,const std::vector<Mix>& cols,
               const std::vector<Edge>& edges,Int threshold,Clock::time_point start,double limit) {
        // A projection of adj(B)*R must be 0 mod det after subtracting
        // nonbasic columns. Divide by the gcd, then optionally project
        // again onto a small divisor. Dijkstra gives a lower bound even
        // when positivity or the other congruences prevent completion.
        denom=det;
        for(auto a:f) denom=std::gcd(denom,a);
        int64_t full=det/denom;
        size=int(std::min<int64_t>(full,4096));
        while(full%size) --size;
        if(size==1) return true;
        for(int j=0;j<4;++j) projection[j]=(f[j]/denom)%size;
        std::vector<Int> weights(size,INF);
        std::vector<Edge> transitions;
        int walked=0;
        for(auto e:edges) {
            if(++walked>256||e.weight>=threshold) break;
            int a=residue(cols[e.column]);
            if(!a||weights[a]!=INF) continue;
            weights[a]=e.weight;
            transitions.push_back({e.weight,a});
        }
        distance.assign(size,INF);
        using Pair=std::pair<Int,int>;
        std::priority_queue<Pair,std::vector<Pair>,std::greater<Pair>> q;
        distance[0]=0;
        q.push({0,0});
        unsigned count=0;
        while(!q.empty()){
            if((++count&127)==0&&std::chrono::duration<double>(Clock::now()-start).count()>=limit) return false;
            auto [cost,node]=q.top();
            q.pop();
            if(cost!=distance[node]) continue;
            for(auto e:transitions) {
                Int v=cost+e.weight;
                if(v>=threshold) break;
                int j=node+e.column;
                if(j>=size) j-=size;
                if(v>=distance[j]) continue;
                distance[j]=v;
                q.push({v,j});
            }
        }
        if(edges.size()>256)
            for(auto& v:distance) v=std::min(v,edges[256].weight);
        return true;
    }
};

int solve(int n,const int *d,const int *a,const int64_t *len,const int *basis,
          const int *warm,double limit,int *out,int64_t *stats) {
    auto start=Clock::now();
    if(n<1||n>20000||limit<=0) return -1;
    std::vector<Mix> cols(n);
    Mix demand{};
    for(int j=0;j<4;++j){
        if(d[j]<0||d[j]>4096) return -1;
        demand[j]=d[j];
    }
    std::vector<bool> basic(n,false);
    for(int i=0;i<n;++i){
        if(len[i]<=0||warm[i]<0||warm[i]>4096) return -1;
        bool any=false;
        for(int j=0;j<4;++j){
            int x=a[i*4+j];
            if(x<0||x>128) return -1;
            cols[i][j]=x;
            any|=(x!=0);
        }
        if(!any) return -1;
    }
    Matrix b{},adj{};
    for(int i=0;i<4;++i){
        int k=basis[i];
        if(k>=n||k<-4) return -1;
        // A HiGHS row variable is a zero-cost artificial column fixed
        // to zero in a system of equalities. Its sign is immaterial.
        if(k<0) b[-1-k][i]=1;
        else {
            basic[k]=true;
            for(int j=0;j<4;++j) b[j][i]=cols[k][j];
        }
    }
    for(int i=0;i<4;++i) for(int j=0;j<4;++j) adj[i][j]=minor3(b,j,i);
    int64_t det=0;
    for(int j=0;j<4;++j) det+=b[0][j]*adj[j][0];
    if(!det) return -1;
    if(det<0){det=-det; for(auto& row:adj) for(auto& x:row) x=-x;}
    stats[0]=det;
    std::vector<Edge> edges;
    Int incumbent=INF,warm_cost=0;
    Four cover{};
    for(int k=0;k<n;++k) {
        for(int j=0;j<4;++j) cover[j]+=int64_t(warm[k])*cols[k][j];
        if(basic[k]) continue;
        auto v=times(adj,cols[k]);
        Int reduced=Int(len[k])*det;
        for(int j=0;j<4;++j) if(basis[j]>=0) reduced-=Int(len[basis[j]])*v[j];
        if(reduced<0) return -2;  // Floating LP basis failed exact feasibility.
        edges.push_back({reduced,k});
        warm_cost+=reduced*warm[k];
    }
    bool feasible=true;
    for(int j=0;j<4;++j) feasible&=cover[j]==demand[j];
    if(feasible) incumbent=warm_cost;
    std::sort(edges.begin(),edges.end(),[](auto& a,auto& b){
        return a.weight!=b.weight?a.weight<b.weight:a.column<b.column;
    });
    bool found=false;
    bool aborted=false;
    std::array<Mod,4> projections{};
    std::array<Mod,6> delayed{};
    constexpr std::array<int,6> first{0,2,5,10,20,40};
    if(det>1&&incumbent>0&&edges.size()<=256) {
        for(int j=0;j<4;++j){
            if(!projections[j].build(adj[j],det,cols,edges,incumbent,start,limit)) return 0;
            if(std::chrono::duration<double>(Clock::now()-start).count()>=limit) return 0;
        }
    }
    // A cost contour keeps a stale incumbent from forcing exhaustive
    // search through large numbers of small reduced-cost branch moves.
    // A large pool may have many near-optimal columns. Give the
    // inexpensive first search time to finish before paying for tables.
    const auto delay=edges.size()<=256?8192:262144;
    Int lower=0;
    for(auto& mod:projections)
        if(!mod.distance.empty()) lower=std::max(lower,mod.distance[mod.residue(demand)]);
    if(lower>=incumbent) return feasible?1:3;
    const int64_t least=*std::min_element(len,len+n);
    if(!feasible) {
        // Every nonzero column consumed uses at least one product.
        // This finite upper bound also covers infeasible demand.
        Int ceiling=Int(*std::max_element(len,len+n))*det*std::accumulate(demand.begin(),demand.end(),0);
        for(auto e:edges) ceiling=std::max(ceiling,e.weight*std::accumulate(demand.begin(),demand.end(),0));
        incumbent=ceiling+1;
    }
    Int contour=std::max(lower,Int(least)*det/64);
    contour=std::max(contour,Int(1));
    while(true) {
        Int cut=std::min(incumbent,contour+1);
        std::vector<State> stack{{0,demand,-1,-1}};
        while(!stack.empty()) {
            State& cur=stack.back();
            if((++stats[1]&1023)==0&&std::chrono::duration<double>(Clock::now()-start).count()>=limit){
                aborted=true;
                break;
            }
            if(stats[1]==delay&&det>1) {
                Four f{};
                for(int j=0;j<4;++j)
                    f[j]=adj[0][j]+7*adj[1][j]+5*adj[2][j]+13*adj[3][j];
                for(size_t i=0;i<first.size();++i) {
                    if(first[i]>=int(edges.size())||edges[first[i]].weight>=incumbent) break;
                    std::vector<Edge> suffix(edges.begin()+first[i],edges.end());
                    if(!delayed[i].build(f,det,cols,suffix,incumbent,start,limit)){
                        aborted=true;
                        break;
                    }
                }
                if(aborted) break;
            }
            if(cur.next<0) {
                if(cur.cost>=cut) {stack.pop_back();continue;}
                if(stats[1]>=delay) {
                    // cur.next = -k-1 on first visit. Every descendant
                    // can only use nonbasic columns with index >= k.
                    int k=-cur.next-1;
                    size_t slot=0;
                    while(slot+1<first.size()&&first[slot+1]<=k) ++slot;
                    auto& group=delayed[slot];
                    if(!group.distance.empty()&&cur.cost+group.distance[group.residue(cur.rem)]>=cut){
                        stack.pop_back();
                        continue;
                    }
                }
                bool prune=false;
                for(auto& mod:projections)
                    if(!mod.distance.empty()&&cur.cost+mod.distance[mod.residue(cur.rem)]>=cut){
                        prune=true;
                        break;
                    }
                if(prune) {stack.pop_back();continue;}
                ++stats[2];
                auto h=times(adj,cur.rem);
                bool exact=true;
                for(int j=0;j<4;++j)
                    if(h[j]<0||(basis[j]<0&&h[j]!=0)||h[j]%det) {exact=false;break;}
                if(exact) {
                    std::fill_n(out,n,0);
                    for(int j=0;j<4;++j) if(basis[j]>=0) out[basis[j]]=int(h[j]/det);
                    for(auto& s:stack) if(s.col>=0) out[s.col]++;
                    incumbent=cut=cur.cost;
                    found=true;
                    stack.pop_back();
                    continue;
                }
                cur.next=-cur.next-1;
            }
            if(cur.next>=int(edges.size())||cur.cost+edges[cur.next].weight>=cut){
                stack.pop_back();
                continue;
            }
            int k=cur.next++;
            auto e=edges[k];
            Mix r{};
            bool fits=true;
            for(int j=0;j<4;++j){
                r[j]=cur.rem[j]-cols[e.column][j];
                fits&=r[j]>=0;
            }
            if(fits) stack.push_back({cur.cost+e.weight,r,-k-1,e.column});
        }
        if(aborted||found||cut>=incumbent) break;
        contour=std::min(incumbent,contour*3/2+1);
    }
    if(aborted) return found?4:0;
    if(found) return 2;
    return feasible?1:3;
}
}

extern "C" int tx_reduced(int n,const int *d,const int *a,const int64_t *len,
       const int *basis,const int *warm,double limit,int *out,int64_t *stats) noexcept {
    try{return solve(n,d,a,len,basis,warm,limit,out,stats);}
    catch(...){return -3;}
}
