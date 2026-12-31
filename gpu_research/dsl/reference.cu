// Standalone Linux benchmark only. Keep the original kernel body and launch shape.
#include "compress.cu"

extern "C" int launch_reference(Outline *shapes, Vec2 *vertices, float *output, int kinds,
                                int biggest, float cell, cudaStream_t stream) {
    static_assert(sizeof(Vec2) == 8);
    Params p{};
    Workspace w{};
    p.cell = cell;
    w.shape = shapes;
    w.vertex = vertices;
    w.sdf = output;
    field<<<dim3((biggest + 255) / 256, kinds), 256, 0, stream>>>(p, w);
    return static_cast<int>(cudaGetLastError());
}
