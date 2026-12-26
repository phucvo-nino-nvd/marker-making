#pragma once
#include <cstddef>
#include <cstdint>

namespace iu4c {
struct Graph { double half,scale; int begin,end,first[64]; };
struct Line { double lo,hi,x0,slope; };
struct Dual { double x,y,first,last,hh; int right[2],left[2]; };

// Owned by one native Tables object. No CUDA headers in the CPU translation unit.
struct Device {
    struct Storage;
    Storage* storage;
    Device();
    ~Device();
    Device(const Device&)=delete;
    Dual* prepare(int n,int m,int turns);
    double* values=nullptr;
    double* cutoffs=nullptr;
    void solve(const Graph*,int,const Line*,int,int n,int m,int turns,double x,uint64_t* stats);
    uint64_t pairs(int n,int count,uint64_t* stats);
};
} // namespace iu4c
