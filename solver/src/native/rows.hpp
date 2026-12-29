#ifdef IU_B911
#include <deque>
#endif /* IU_B911 */
// Repeating principal-piece columns. All coordinates in mm.
// A proposal is not an accepted marker until the final checker accepts it.
#pragma once
#include "relax.hpp"
#include <map>
#include <unordered_set>
#include <numeric>
#include <cmath>
#include <array>
#include <cstdint>
namespace iu {
namespace strips {
constexpr int MX=16;
struct Step {double dx,dy;};
struct Item {double x,y;int k;};
struct Row {
    std::array<Item,MX> a{};
    int n=0;
    double area=0.,left=INF,right=-INF,high=0.,value=0.;
    uint64_t sig=0;
};
struct Run {
    Tables &t;
    double W,P;
    vector<int> ids;
    vector<V> h;
    vector<double> area;
    vector<Step> lut;
    vector<int> cap;
    vector<uint64_t> keys;
    std::mt19937_64 rng;
    int n;
    double phase_weight, noisy;
    Run(Tables &t_,double p,int m,const int* shapes,const int* limits,int fixed,
        uint64_t seed,double penalty,double noise)
        : t(t_), W(t.W), P(p), rng(seed), phase_weight(penalty), noisy(noise) {
        for(int j=0;j<m;j++) {
            uint64_t key=rng();
            for(int bit=0;bit<=(1-fixed);++bit) {
                int id=shapes[j]*2+bit;
                const auto &b=t.shapes[0].at(id);
                if(b.half.x>P+EPS||b.half.y*2>W+EPS||limits[j]<=0)continue;
                if(t.get(id,id).hi(0)>P+EPS)continue;
                ids.push_back(id); h.push_back(b.half); area.push_back(b.area);
                keys.push_back(key); cap.push_back(limits[j]);
            }
        }
        n=(int)ids.size();
        lut.resize(n*n);
    }
    // Translation in x between two rows, plus the wrap to the neighbouring column.
    double need(int a,int b,double dx) {
        double r=h[a].x+h[b].x;
        dx-=std::round(dx/P)*P;
        auto f=t.get(ids[a],ids[b],true);
        double d=0.;
        for(int k=-2;k<=2;k++){
            double u=dx+k*P;
            if(std::abs(u)<r-EPS)d=std::max(d,f.hi(u));
        }
        return std::max(d,0.);
    }
    double rnd() {return std::generate_canonical<double,52>(rng);}
    Step best(int a,int b,int grid) {
        double score=INF;
        Step z{};
        auto probe=[&](double x) {
            double d=need(a,b,x);
            double q=d+phase_weight*std::abs(x);
            if (q<score) {z={x,d};score=q;}
        };
        // Include box contacts and profile transitions near both alignments.
        probe(0);
        double s=P/grid;
        for(int i=1;i<=grid/2;i++) {probe(i*s);probe(-i*s);}
        double r=P-h[a].x-h[b].x;
        probe(r);probe(-r);
        if(grid>=32) {
            auto f=t.get(ids[a],ids[b],true);
            for(const auto& e:f.right->segments){
                for(double dx:{e.lo,e.hi}){
                    dx-=std::round(dx/P)*P;
                    probe(dx);
                }
            }
        }
        for(double stride=s*.5;stride>.002;stride*=.5){
            double x=z.dx;
            probe(x-stride);probe(x+stride);
        }
        return z;
    }
    bool extend(const Row &r,int j,Row &z) {
        double x=0,y=h[j].y;
        if(r.n) {
            int count=0;
            for(int i=0;i<r.n;i++)count+=keys[r.a[i].k]==keys[j];
            if(count>=cap[j])return false;
            auto last=r.a[r.n-1];
            auto step=lut[last.k*n+j];
            x=last.x+step.dx;
            double mid=.5*(r.left+r.right);
            x-=std::round((x-mid)/P)*P;
            y=std::max(y,last.y+step.dy);
            if(y+h[j].y>W+EPS)return false;
            for(int i=r.n-2;i>=0;i--){
                auto v=r.a[i];
                if(v.y+h[v.k].y<=y-h[j].y+EPS)continue;
                y=std::max(y,v.y+need(v.k,j,x-v.x));
                if(y+h[j].y>W+EPS)return false;
            }
        }
        z=r;
        z.a[z.n++]={x,y,j};
        z.sig+=keys[j];
        z.left=std::min(z.left,x-h[j].x);
        z.right=std::max(z.right,x+h[j].x);
        z.high=std::max(z.high,y+h[j].y);
        z.area+=area[j];
        // Account for the breadth still needed at the growing boundary.
        z.value=z.area/P-y-h[j].y*.24 - phase_weight*(z.right-z.left-P)
                + noisy*(rnd()-.5);
        return true;
    }
    vector<Row> run(int grid,int width,int keep,int depth, Search& search) {
        if(width<1||depth<1||depth>MX||keep<1||grid<1||n>128||!(P>0))throw std::invalid_argument("limits");
        for(int a=0;a<n;a++) {
            if(search.expired())return {};
            for(int b=0;b<n;b++) lut[a*n+b]=best(a,b,grid);
        }
        vector<Row> beam(1),candidates,found;
        for(int q=0;q<depth&&!beam.empty()&&!search.expired();q++) {
            candidates.clear();
            for(auto& b:beam) for(int j=0;j<n;j++) {
                Row z;
                if(extend(b,j,z))candidates.push_back(z);
            }
            // Preserve multiple histograms and up to one alternative per final item.
            auto high=[](const Row& a,const Row& b){return a.value>b.value;};
            std::sort(candidates.begin(),candidates.end(),high);
            beam.clear();
            std::unordered_set<uint64_t> seen;
            for(const auto& z:candidates){
                if(seen.insert(z.sig^(uint64_t(z.a[q].k+1)*0x7fffffffUL)).second)beam.push_back(z);
                if((int)beam.size()>=width)break;
            }
            // Return compact terminal stacks. The caller handles remaining space.
            auto dense=[this](const Row& a,const Row& b) {
                return a.area/P-.11*(a.right-a.left)>b.area/P-.11*(b.right-b.left);
            };
            std::sort(candidates.begin(),candidates.end(),dense);
            seen.clear();
            for(const auto& z:candidates) {
                if(seen.insert(z.sig).second)found.push_back(z);
                if((int)seen.size()>=keep)break;
            }
        }
        return found;
    }
};

struct Cell {
    Layout pieces;
    double area;
    double pitch;
    double span;
    double high;
    vector<std::pair<int,int>> counts;
};

#ifdef IU_B911
// Included inside namespace iu::strips, after Cell. Free rotation only.
struct Slots {
    Search& s;
    struct Bar {double x,y,dy;Band band;};
    vector<Bar> barriers;
    vector<double> probes;
    vector<std::pair<double,double>> ranges;
    explicit Slots(Search& search):s(search) {
        barriers.reserve(32); probes.reserve(128); ranges.reserve(96);
    }

    // All positions are normalized modulo P. Touching a neighbour across
    // a seam is legal, but interpenetration must be excluded on both sides.
    bool insert(Cell &c,int key,double bias,bool top,int grid) {
        const double P=c.pitch,W=s.W;
        auto &shape=s.table.shapes[0][2*key];
        V h=shape.half;
        if(h.x>P+EPS || h.y*2>W+EPS || shape.area+c.area>W*P+EPS ||
           s.table.get(2*key,2*key).hi(0.)>P+EPS)return false;
        double score=INF;
        Placed best{};
        probes.clear();
        for(int i=0;i<grid;i++)probes.push_back((W-2*h.y)*(i+.5)/grid+h.y);
        probes.push_back(h.y);probes.push_back(W-h.y);
        for(auto& p:c.pieces) {
            double lo=p.p.y-p.half.y-h.y,hi=p.p.y+p.half.y+h.y;
            if(lo>=h.y)probes.push_back(lo);
            if(hi<=W-h.y)probes.push_back(hi);
        }
        for(int bit=0;bit<=1;bit++) {
            int id=2*key+bit;
            barriers.clear();
            for(auto &b:c.pieces)barriers.push_back({b.p.x,b.p.y,b.half.y+h.y,s.table.get(b.id,id)});
            for(double y:probes) {
                ranges.clear();
                bool blocked=false;
                for(auto &b:barriers) {
                    double dy=y-b.y;
                    if(std::abs(dy)>=b.dy-EPS)continue;
                    double x=b.x+b.band.lo(dy),w=b.band.hi(dy)+b.x-x;
                    if(w>P+EPS){blocked=true;break;}
                    x-=P*std::floor(x/P);
                    if(x+w>P-EPS)ranges.emplace_back(x-P,x+w-P);
                    ranges.emplace_back(x,x+w);
                }
                if(blocked)continue;
                std::sort(ranges.begin(),ranges.end());
                auto gap=[&](double a,double b) {
                    if(b<a-EPS)return;
                    // Prefer a tight pocket and a small open-end overhang.
                    for(double x:{a,b}) {
                        double origin=0.5*(c.span);
                        x-=std::round((x-origin)/P)*P;
                        double overshoot=std::max(0.,h.x-x)+std::max(0.,x+h.x-c.span);
                        double cost=overshoot*.38+(b-a)*bias+.014*(top?W-y:y);
                        if(cost<score) {best={{x,y},h,id};score=cost;}
                    }
                };
                double prev=0.;
                for(auto [x1,x2]:ranges) {
                    if(x1>=-EPS)gap(prev,x1);
                    prev=std::max(prev,x2);
                    if(prev>P+EPS)break;
                }
                gap(prev,P);
            }
            if(s.expired())return false;
        }
        if(score==INF)return false;
        if(best.start()<0.) {
            double off=-best.start();
            for(auto &p:c.pieces)p.p.x+=off;
            best.p.x+=off;
            c.span+=off;
        }
        c.pieces.push_back(best);
        c.span=std::max(c.span,best.end());
        c.high=std::max(c.high,best.p.y+h.y);
        c.area+=shape.area;
        c.counts.emplace_back(key,1);
        return true;
    }

    void augment(Cell &c,int copies,const vector<int> &remaining,const vector<int> &shapes) {
        auto spare=remaining;
        for(auto [j,num]:c.counts)spare[j]-=copies*num;
        vector<std::pair<double,int>> ids;
        for(int k:shapes)if(spare[k]>=copies) {
            double a=s.table.shapes[0][2*k].area;
            if(a+c.area>c.pitch*s.W+EPS)continue;
            ids.emplace_back(-a*(.65+s.random()*.7),k);
        }
        std::sort(ids.begin(),ids.end());
        double bias=.04+.20*s.random();
        bool top=s.pick(2);
        for(auto [cost,k]:ids) {
            if(c.pieces.size()>=22||s.expired())break;
            int cap=std::min(spare[k]/copies,2);
            for(int j=0;j<cap;j++)if(!insert(c,k,bias,top,37))break;
        }
    }
};


#endif /* IU_B911 */
// Compute a finite boundary cut for a cylindrical row. Changing the phase
// by one pitch is an exact translation of the same repeating arrangement.
inline void cut(Cell &c) {
    Layout best=c.pieces, temp=best;
    for(const auto &z:c.pieces) {
        double u=z.start(), lo=INF, hi=-INF;
        for(size_t j=0;j<c.pieces.size();++j) {
            auto p=c.pieces[j];
            p.p.x-=std::floor((p.start()-u+EPS)/c.pitch)*c.pitch;
            lo=std::min(lo,p.start()); hi=std::max(hi,p.end());
            temp[j]=p;
        }
        if(hi-lo<c.span-EPS) {
            best=temp;
            c.span=hi-lo;
            for(auto& b:best)b.p.x-=lo;
        }
    }
    c.pieces=std::move(best);
}

inline bool anchor(Search &s, Layout &a, const vector<int> &ids, int style) {
    int n=int(ids.size());
    vector<int> data;
    vector<double> xyz;
    for(int j:ids) {
        const auto &p=a[j];
        data.insert(data.end(),{p.id/2,s.spec[j].turn,0,-1});
        xyz.insert(xyz.end(),{p.start(),p.p.y-p.half.y,(p.id&1)?180.:0.});
    }
    double left=std::chrono::duration<double>(s.deadline-Clock::now()).count();
    if(left<=0.)return false;
    Search sub(s.table,n,data.data(),xyz.data(),s.rng(),left);
    Layout b=sub.input;
    if(!sub.feasible(b)) {
        b=reconcile(sub,b,3);
        if(b.empty())return false;
    }
    if(style)compress_axis(sub,b,false,style>=2 && sub.pick(2));
    if(style>=2){
        compress_axis(sub,b,true,style>=3 && sub.pick(2));
        compress_axis(sub,b);
    }
    if(!sub.feasible(b))return false;
    for(int i=0;i<n;i++)a[ids[i]]=b[i];
    s.evals+=sub.evals;
    return true;
}
} // namespace strips

// Style 16. No manual locks. For grouped rotation, assign whole sets to
// alternating half-turns before selecting the rows which consume them.
// The outer search chooses a product mix and verifies the complete output.
#ifndef IU_B911
inline Layout row_layout(Search& s,int levels) {
#else /* IU_B911 */
inline Layout row_layout(Search& s,int levels,bool augment_rows,double* log) {
#endif /* IU_B911 */
    using namespace strips;
    if(s.n<4 || s.n>800 || s.expired())return {};
    auto& lib=s.table.shapes[0];
    bool grouped=std::any_of(s.spec.begin(),s.spec.end(),[](const Spec &v){return v.group>=0;});
    int phase0=grouped?s.pick(2):0;
    vector<vector<int>> available(grouped?lib.size():lib.size()/2);
    vector<int> totals(lib.size()/2);
    vector<int> shapes;
    double max_area=0,max_width=0;
    bool fixed=false;
    for(int i=0;i<s.n;i++) {
        const auto& a=s.spec[i];
        if(a.locked || a.turn==1 || (grouped && (a.group<0 || a.turn>=0)))return {};
        fixed|=a.turn==0;
        int k=a.shape/2;
        if(totals[k]++==0)shapes.push_back(k);
        int slot=grouped?2*k+((a.group+phase0)&1):k;
        available[slot].push_back(i);
        if(lib[a.shape].area>max_area) {
            max_area=lib[a.shape].area;
            max_width=lib[a.shape].half.x*2;
        }
    }
    // No assumptions about piece names, equal quantities or garment type.
    double threshold=.35, relative=.61;
    if(s.pick(3)==0) {
        threshold=.23+.38*s.random();
        relative=.48+.30*s.random();
    }
    vector<int> ids,limits;
    vector<double> periods;
    for(int k:shapes) {
        auto& b=lib[2*k];
        if(b.area<threshold*max_area || 2*b.half.x<relative*max_width)continue;
        ids.push_back(k);
        limits.push_back(totals[k]);
        periods.push_back(std::max(b.half.x,s.table.get(2*k,2*k).hi(0.)));
    }
    if(ids.empty() || ids.size()>24)return {};
    std::sort(periods.begin(),periods.end());
    periods.erase(std::unique(periods.begin(),periods.end()),periods.end());
    if(periods.size()>5) {
        double last=periods.back();
        periods.pop_back();
        std::shuffle(periods.begin(),periods.end(),s.rng);
        periods.resize(4);
        periods.push_back(last);
    }
    double phase=.004+.062*s.random(),noise=12.*s.random();
    int beam=std::clamp(levels,32,144);
    vector<Cell> cells;
    for(double pitch:periods) {
        if(s.expired())break;
        Run belt(s.table,pitch,int(ids.size()),ids.data(),limits.data(),int(fixed),s.rng(),phase,noise);
        auto rows=belt.run(40,beam,44,9,s);
        for(const Row& z:rows) {
            if(z.area<.51*pitch*s.W)continue;
            Cell c{{},z.area,pitch,z.right-z.left,z.high,{}};
            std::map<int,int> counts;
            for(int j=0;j<z.n;j++){
                auto e=z.a[j];
                int id=belt.ids[e.k];
                c.pieces.push_back({{e.x-z.left,e.y},belt.h[e.k],id});
                counts[grouped?id:id/2]++;
            }
            c.counts.assign(counts.begin(),counts.end());
            cells.push_back(std::move(c));
        }
    }
    if(cells.empty()||s.expired())return {};
    // Select complete repeated rows without exceeding any type count.
    // The remaining copies are inserted individually into available gaps.
    vector<std::pair<Cell*,int>> chosen;
    int variant=s.pick(3);
    double floor=variant ? .72+.11*s.random() : .56+.18*s.random();
    double penalty=.05+.40*s.random();
    vector<int> remaining;
    for(const auto &group:available)remaining.push_back(int(group.size()));
#ifdef IU_B911
    std::deque<Cell> occupied;
    if (augment_rows) {
    bool augment=!fixed&&!grouped;
    Slots slots(s);

    double preference=.42+.5*s.random();
    const int number=4+s.pick(6);
    for(int round=0;round<24;round++) {
        using Option=std::tuple<double,Cell*,int>;
        vector<Option> shortlist;
        for(auto &c:cells) {
            int copies=s.n;
            for(auto [j,n]:c.counts)copies=std::min(copies,remaining[j]/n);
            if(copies<1)continue;
            double score=c.area/(s.W*(c.pitch+penalty*(c.span-c.pitch)/copies));
            if(variant==2)score*=.97+.05*s.random();
            shortlist.emplace_back(score,&c,copies);
        }
        if(shortlist.empty())break;
        int count=std::min<int>(augment?number:1,shortlist.size());
        std::partial_sort(shortlist.begin(),shortlist.begin()+count,shortlist.end(),
                          [](const Option& a,const Option& b){return std::get<0>(a)>std::get<0>(b);});
        double best=round?floor:0.;
        Cell win{};
        int ncopy=0;
        for(int x=0;x<count;x++){
            auto [value,source,copies]=shortlist[x];
            Cell c=*source;
            if(augment && !s.expired())slots.augment(c,copies,remaining,shapes);
            double score=value*(1+preference*(c.area/source->area-1));
            score*=1.-std::min(.15,.2*(c.span-source->span)/(c.pitch*copies));
            if(score>best){best=score;win=std::move(c);ncopy=copies;}
        }
        if(!ncopy)break;
        for(auto [j,n]:win.counts)remaining[j]-=n*ncopy;
        auto &part=occupied.emplace_back(std::move(win));
        chosen.emplace_back(&part,ncopy);
    }

    } else {
#endif /* IU_B911 */
    for(int round=0;round<24;round++) {
        double best=round?floor:0.;
        Cell *win=nullptr;
        int count=0;
        for(auto &c:cells) {
            int copies=s.n;
            for(auto [j,n]:c.counts)copies=std::min(copies,remaining[j]/n);
            if(copies<1)continue;
            double score=c.area/(s.W*(c.pitch+penalty*(c.span-c.pitch)/copies));
            if(variant==2)score*=.97+.05*s.random();
            if(score>best){best=score;win=&c;count=copies;}
        }
        if(!win)break;
        for(auto [j,n]:win->counts)remaining[j]-=n*count;
        chosen.emplace_back(win,count);
    }
#ifdef IU_B911
    }
#endif /* IU_B911 */
    if(chosen.empty())return {};
    int mode=s.pick(4);
    if(mode)std::shuffle(chosen.begin(),chosen.end(),s.rng);
    Layout layout=s.input;
    vector<int> pinned,todo;
    double start=0;
    for(auto [c,copies]:chosen) {
        if(mode>=2)cut(*c);
        bool flip=!grouped && !fixed && mode && s.pick(2);
        double dy=mode?(s.W-c->high)*s.random():0.;
        double len=c->span+(copies-1)*c->pitch;
        for(int q=0;q<copies;++q)for(auto b:c->pieces) {
            auto &slots=available[grouped?b.id:b.id/2];
            if(slots.empty())return {};
            int j=slots.back();
            slots.pop_back();
            b.p.x+=q*c->pitch;
            b.p.y+=dy;
            if(flip) {
                b.p={len-b.p.x,s.W-b.p.y};
                b.id^=1;
            }
            b.p.x+=start;
            layout[j]=b;
            pinned.push_back(j);
        }
        start+=len;
    }
    if(!anchor(s,layout,pinned,s.pick(4)) || s.expired())return {};
    for(auto &slots:available)todo.insert(todo.end(),slots.begin(),slots.end());
    int style=s.pick(6)%5;
    double noise_scale=style==4?s.random()*.44:0.;
    vector<double> key(s.n);
    for(int i:todo) {
        V h=layout[i].half;
        double a=lib[layout[i].id].area;
        if(style==1)a=h.x*h.y;
        if(style==2)a=h.x*std::sqrt(h.y);
        if(style==3)a=std::max(h.x,h.y)*std::sqrt(a);
        key[i]=a*(1.+noise_scale*(s.random()-.5));
    }
    std::stable_sort(todo.begin(),todo.end(),[&](int i,int j){return key[i]>key[j];});
#ifdef IU_B911
    const auto before=Clock::now();
    const auto frame=layout;
#endif /* IU_B911 */
    Insertion(s).fill(layout,todo,style,std::clamp(levels,28,96));
#ifdef IU_B911
    const auto finished=Clock::now();
    if (todo.size()<4 || fixed || grouped)return layout;
    double core=0.,best=Search::length(layout);
    for(int i:pinned)core=std::max(core,layout[i].end());
    if(core+EPS>=best)return layout;
    if(finished+(finished-before)*11/10<=s.deadline) {
    // Detect which types force a new section. Promote types consuming
    // tail space disproportionately, before their pockets disappear.
    vector<double> score(lib.size()/2),weight(lib.size()/2);
    double edge=std::min(core,best*.88);
    for(int i:todo) {
        const auto& b=layout[i];
        double z=std::max(0.,b.end()-edge)/(best-edge);
        double pressure=std::min(1.,std::max(0.,b.end()-edge)/(2*b.half.x));
        score[b.id/2]+=pressure*(.25+.75*z);
        weight[b.id/2]+=1.;
    }
    double gain=2.+4.*s.random();
    for(int i:todo) {
        int k=layout[i].id/2;
        key[i]=lib[2*k].area*(1.+gain*std::sqrt(score[k]/weight[k]));
    }
    std::stable_sort(todo.begin(),todo.end(),[&](int i,int j){return key[i]>key[j];});
    Layout other=frame;
    Insertion extra(s);
    extra.tight=.12+.77*s.random();
    log[4]=1.;
    log[5]=todo.size();
    if(extra.fill(other,todo,s.pick(4),std::clamp(levels,28,96),best-EPS,&log[6])
       && Search::length(other)<best-EPS && s.feasible(other)){
        layout=std::move(other);
        best=Search::length(layout);
        log[7]=1.;
    }
    }
    // The immutable frame is already installed. Allocate short suffix
    // retries only once the actual insertion runtime and quality are known.
    const auto start_local=Clock::now();
    if(start_local>=s.deadline)return layout;
    double ideal=0.;
    for(const auto& spec:s.spec)ideal+=lib[spec.shape].area/s.W;
    if(!(ideal>0.))return layout;
    log[8]=ideal;
    log[9]=best;
    auto allowance=s.table.follow.trials(best/ideal,s.n,s.rng,s.spec);
    log[10]=allowance;
    const double per=std::chrono::duration<double>(finished-before).count()/todo.size();
    for(int k=0;k<allowance;++k) {
        if(best<=core+EPS || s.expired())break;
        vector<int> subset;
        double reach=k==0 ? .018 : .025+.067*s.random();
        double edge=best-std::min(950.,std::max(95.,best*reach));
        for(int i:todo)if(layout[i].end()>edge)subset.push_back(i);
        if(subset.empty())break;
        const double left=std::chrono::duration<double>(s.deadline-Clock::now()).count();
        if(left<per*subset.size()*2.4+.0003)break;
        if(k==0){
            for(int i:subset)key[i]=lib[layout[i].id].area;
        } else {
            const double gain=.4+2.8*s.random();
            for(int i:subset) {
                double difficulty=(layout[i].end()-edge)/(best-edge);
                double area=lib[layout[i].id].area;
                key[i]=area*(1.+gain*difficulty)*(.87+.26*s.random());
            }
        }
        std::stable_sort(subset.begin(),subset.end(),[&](int i,int j){return key[i]>key[j];});
        Layout trial=layout;
        Insertion move(s);
        if(k>0)move.tight=.15+.70*s.random();
        ++log[11];
        log[12]+=subset.size();
        if(!move.fill(trial,subset,k==0 ? 0:s.pick(4),std::clamp(levels,28,96),best-EPS))continue;
        double length=Search::length(trial);
        if(length<best-EPS && s.feasible(trial)) {
            ++log[13];
            log[15]+=best-length;
            best=length;
            layout=std::move(trial);
        }
    }
    log[14]=std::chrono::duration<double>(Clock::now()-start_local).count();

#endif /* IU_B911 */
    return layout;
}
} // namespace iu
