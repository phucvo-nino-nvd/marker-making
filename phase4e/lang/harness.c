/* Separate DSO to keep each timed call through the same C ABI. */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <time.h>

typedef struct { double x,y,hx,hy; int32_t id; } Box;
typedef size_t (*Gather)(const Box*,size_t,double*,uint64_t*);

static uint64_t now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return (uint64_t)t.tv_sec*1000000000+t.tv_nsec;
}

uint64_t bench(Gather call,const Box* a,size_t n,double* scratch,uint64_t* out,
               size_t passes,size_t expected) {
    const uint64_t start=now();
    for (size_t t=0;t<passes;++t) if (call(a,n,scratch,out)!=expected) return 0;
    return now()-start;
}
