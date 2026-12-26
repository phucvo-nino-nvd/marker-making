# CUDA candidates for e0903e7

Run from the repository root. Use a dedicated output directory for each
variant. Existing `compress.cu` and `slots.cu` files there will be replaced.

```sh
python gpu_research/candidates/generate.py --list
python gpu_research/candidates/generate.py --variant warp --out build/warp
nvcc --fatbin --std=c++17 -O3 -arch=sm_80 -I solver/cuda build/warp/compress.cu -o build/warp/compress.fatbin
nvcc --fatbin --std=c++17 -O3 -arch=sm_80 -I solver/cuda build/warp/slots.cu -o build/warp/slots.fatbin
python -B -m unittest discover -s gpu_research/candidates
```

The generator checks both original kernel hashes after normalizing CRLF.
The `baseline` variant copies the checkout's sources. Select its two fatbins
to revert an experiment. CPU search, kernel entry points, launch dimensions,
ABI, and compiler math flags stay unchanged. Normal solver builds still use
the originals.

| Variant | Change | Invariant |
| --- | --- | --- |
| `warp` | Carry a lane index with the largest collision error, then fetch its four values once. | The strict `>` comparisons still visit shifts 16, 8, 4, 2, 1. Lane 16 wins a tie against lane 1. All lanes participate before the lane-zero branch. |
| `update` | After the stride-64 barrier, warp zero reads the last 64 pairs of energy and peak values and reduces them in registers. | Same FP32 addition order for lane zero. The original barrier after publishing `improved` remains. Requires the existing 256-thread block. |
| `slots` | Reduce the unsigned high word of the packed key, then minimize the low word only among tied lanes. | The entire 64-bit order and all-ones sentinel are preserved. Only lane zero consumes either warp minimum. |
| `combined` | All three changes. | Measure separately to detect interactions. |

## Local evidence and limits

Offline compilation with CUDA 13.0.88 targeting SM80 on Windows gave the
following static counts from `cuobjdump --dump-sass` and `-Xptxas=-v`.

| Kernel | Static instructions, baseline → combined | Registers per thread, baseline → combined |
| --- | --- | --- |
| `collisions` | SHFL 25 → 14 | 56 → 56 |
| `update` | BAR.SYNC 10 → 4, SHFL 0 → 11 | 40 → 40 |
| `fill_slots` | SHFL 21 → 0, REDUX 1 → 6 | 48 → 48 |

Both builds reported zero spill loads and stores. Compiler versions can
change these counts. The tests model the reductions on the CPU and check
source generation. Device parity and wall time still need measurement.
Compare slot outputs exactly and isolate the update test with identical input
pushes. Collision pushes use floating-point atomic additions, so scheduling
can change accumulation order even between baseline runs. Repeat matched
runs with the same initial data and check candidate layouts with the original
host validation before drawing conclusions.
