#pragma once
#include <array>
#include <algorithm>
#include <cmath>
#include <limits>
#include <map>
#include <vector>

namespace iu {
// Allocate optional repairs on a record event, not on all attractive draws.
// Group-level evidence controls the initial effort for a previously unseen mix.
struct Followups {
    static constexpr int N=48;
    struct Pool {
        std::array<double,N> first{},delta{};
        int observations=0, attempts=0;
    };
    struct Record {
        double previous=std::numeric_limits<double>::infinity();
        int count=0;
    };
    std::array<Pool,4> data{};
    std::map<std::vector<int>,Record> counts;
    Record* current=nullptr;
    int key=0,allowance=0;

    template<typename Specs,typename RNG>
    int trials(double initial,int n,RNG& rng,const Specs& specs) {
        std::vector<int> code;
        code.reserve(n);
        for(auto& p:specs)code.push_back(p.shape);
        current=&counts[code];
        key=(n>64)+(n>128)+(n>256);
        auto& p=data[key];
        int hist=std::min(p.observations,N),was=std::min(p.attempts,N);
        int better=0;
        for(int j=0;j<hist;j++)better+=p.first[j]<initial;
        // Exploratory chance is independent of current utilization.
        if(current->count==0) {
            if(hist<4 || better*4<=hist)return allowance=3;
            if(better*2<=hist || rng()%8==0)return allowance=1;
            return allowance=0;
        }
        const double gap=initial-current->previous;
        if(gap<-1.e-10)return allowance=4;
        if(was>2){
            int promising=0;
            for(int j=0;j<was;j++)promising+=p.delta[j]>gap+1.e-10;
            if(promising*4>was)return allowance=2;
            if(promising*9>was)return allowance=1;
        }
        return allowance=int(rng()%21==0);
    }
    void observe(double initial,double after) {
        current->previous=std::min(current->previous,after);
        ++current->count;
        auto& pool=data[key];
        pool.first[pool.observations++%N]=initial;
        if(allowance)pool.delta[pool.attempts++%N]=std::max(0.,initial-after);
    }
};
} // namespace iu
