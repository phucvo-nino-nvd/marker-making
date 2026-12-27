#pragma once
#include <stdint.h>

// Host ABI. Keep in sync with contact/outline/gpu.rs.
struct Vec2 {
    float x, y;
};
struct Outline {
    int first, count, points, samples;
    int offset, nx, ny;
    float x0, y0, inv_radius, radius;
};
struct Pose {
    float x, y, angle;
    int kind;
};
struct Pair {
    int i, j;
};
struct Params {
    int kinds, points, pieces, pairs, cells, lanes, steps;
    uint32_t seed;
    float width, height, excess, cell, travel;
};
struct Score {
    float energy, worst;
};
struct Stats {
    uint64_t workspace;
    int steps, line;
    float setup_ms, elapsed_ms;
};
static_assert(sizeof(Outline) == 44 && sizeof(Pose) == 16 && sizeof(Params) == 52 &&
              sizeof(Stats) == 24);

// Device workspace. A single allocation lives for a complete population search.
struct State {
    float x, y, angle, cos_a, sin_a;
    float vx, vy, omega;
};
struct Push {
    float x, y, angle, weight, energy, peak;
};
struct Workspace {
    Outline *shape;
    Vec2 *vertex;
    Pose *input;
    Pair *pair;
    float *sdf;
    float *pressure;
    State *state;
    Push *push;
    Pose *best;
    Score *score;
};
