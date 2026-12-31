# Polygon field experiment

This isolated Linux microbenchmark compares one FP32 field construction in
[compress.cu](../../solver/cuda/compress.cu) with [field_triton.py](field_triton.py).
It does not change the solver or validate a complete layout.

Run from the repository root. The CPU check uses only the Python standard
library and checks host geometry packing, including a square and triangle.
The GPU run requires NVIDIA CUDA, CUDA-enabled PyTorch, compatible Triton,
and nvcc with a C++17 host compiler. The reference wrapper includes the
original source and builds in a temporary directory for the current GPU.

```sh
python gpu_research/dsl/field_bench.py --cpu-check --sets 000002
python gpu_research/dsl/field_bench.py --sets 000002 --out /tmp/field.json
```

For each comma-separated set number the first active polygon is the small
case and all active polygons form the mixed case. No copies, rotations or
circle primitives enter this kernel. The input format mirrors the field
subset of [Batch::shape](../../solver/src/contact/outline/gpu.rs) with
bounding-box centering, 3 mm padding and 0.5 mm cell size. Unused boundary
samples are omitted. Both implementations read the same buffers and use
256 threads per block over the largest grid by number of polygons.

The first launch of each kernel writes a separate NaN-initialized buffer.
All cells must be finite with absolute error at most
`1e-4 mm + 1e-5 * abs(reference)`. Sign differences are counted separately
and fail outside a 1e-4 mm boundary band. Failed cases skip timing and the
process exits 1 after emitting JSON. Build and runtime errors raise directly.

After validation and five warm-ups per kernel, CUDA events measure 25 batches
of 20 launches on one stream, alternating which implementation runs first.
Each graph gets one untimed replay. Reported microseconds divide batch time
by the launch count. `cuda_over_triton` is the ratio of median times, with
values above one favoring Triton. To change sampling use `--warmup`,
`--repeat` and `--batch`. On hosts without graph support, rerun with
`--eager` and keep results separate because host dispatch can limit throughput.

Compilation, allocation, upload, and validation are outside the timed region.
Repeated graphs reuse buffers and can benefit from hot caches. Results measure
this field operation alone and do not establish end-to-end speed or quality.
