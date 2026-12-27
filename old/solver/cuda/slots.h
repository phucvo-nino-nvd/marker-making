#pragma once
#include <stdint.h>
struct SlotBatch {
    int rows, width, capacity, layouts;
    int objects, variants, spans, rotations;
    int solid; // leading lanes with a separate, solid mask
};
struct Interval {
    uint16_t l, r;
};
struct Section {
    uint16_t l, r, dy, pocket; // optional positive offset to an inner free interval
};
struct Form {
    int start, height, width;
};
struct Pick {
    uint16_t first, count, slope, kind;
};
struct Result {
    uint16_t x, y, form, kind;
};
static_assert(sizeof(SlotBatch) == 36 && sizeof(Form) == 12 && sizeof(Section) == 8 &&
              sizeof(Pick) == 8 && sizeof(Result) == 8);
struct Plan {
    Interval *init, *gaps;
    int *init_len, *length;
    Form *forms;
    Section *slices;
    Pick *order;
    uint32_t *lower;
    Result *result;
};
