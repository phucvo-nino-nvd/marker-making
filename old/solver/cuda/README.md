# Optional CUDA search

The default Cargo build stays CPU-only. The optional build embeds an A100 SM 80 fat binary and loads the NVIDIA driver at runtime. It uses no model weights, network requests or additional Rust crates.

## Reproduce the build

The experiment used Linux x86-64, Rust 1.100.1, NVIDIA driver 580.82.07 and CUDA 12.8. Run from the repository root with Cargo dependencies already cached. These fixed-sheet commands require the 1 mm build. See the [paired benchmark guide](../../perf/README.md) for the shared Python runner.

```bash
export CARGO_NET_OFFLINE=true
export CUDA_HOME=/usr/local/cuda-12.8
export IU_CUDA=1
export CUDA_VISIBLE_DEVICES=""
cargo build --locked --offline --release --manifest-path old/solver/Cargo.toml --features train-gap-1mm --target-dir old/solver/target/train-gap1
cargo test --locked --offline --release --manifest-path old/solver/Cargo.toml --features train-gap-1mm --target-dir old/solver/target/train-gap1
```

## Assign one authorized card

The following example uses physical GPU 0 on the research server. Confirm the physical device and UUID against the team's current allocation before assigning another machine. An ordinal, an incomplete UUID, more than one device, or a missing gate disables GPU proposals.

```bash
set -eu
nvidia-smi -i 0 --query-gpu=index,name,uuid,memory.free,utilization.gpu --format=csv
uuid="$(nvidia-smi -i 0 --query-gpu=uuid --format=csv,noheader)"
test "$uuid" = "GPU-4a898d48-860a-9abc-bda7-59057400018e"
export CUDA_VISIBLE_DEVICES="$uuid" IU_CUDA_UUID="$uuid"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export IU_CUDA_GATES="$PWD/runs/gpu-gates"
mkdir -p "$IU_CUDA_GATES"
touch "$IU_CUDA_GATES/0"
cargo test --locked --offline --release --manifest-path old/solver/Cargo.toml --features train-gap-1mm --target-dir old/solver/target/train-gap1 \
  -- --ignored --test-threads=1 device_result_passes
```

All workers in the same comparison must inherit the same gate directory. Use a single launch group. An exclusive, nonblocking file lock covers one entire CUDA batch, including initialization and context destruction. The gate file is empty and carries no problem data. Workers missing a lease continue CPU search. The CPU benchmark uses the same 64 pairs of cores on this server. The batch limit controls accelerator contention independently.

## Run one instance

```bash
IU_NEST_BIN="$PWD/old/solver/target/train-gap1/release/nest" \
  .venv/bin/python -m old.solve "$INPUT_JSON" "$OUTPUT_JSON" --time-limit 290 --seed 223 --threads 2
```

The GPU only proposes translations and rotations. The CPU reconstructs the original input, checks quantities and verifies geometry with f64 before the usual checkpoint path. The solver watchdog and the independent checker are unchanged. Device or lease failure keeps the CPU path active. Simultaneous force accumulation uses floating-point atomics, so small numeric variations are possible even at a fixed seed. Compare complete, independently checked runs.

To build the CPU path again, unset IU_CUDA and run the ordinary Cargo build. Use the original CPU worktree for CPU benchmarks.

## Parallel completion of a partial layout

The optional slot kernel starts with a fixed set of rows already constructed on the CPU. Each block owns a distinct copy of the free intervals. One thread searches a series of orientation and vertical position pairs. Translations along the strip use units of 1/8 mm. Free intervals are rounded inward and pieces outward. Each order uses four blocks. They score a left placement, gap fragmentation, the change in enclosed voids and a combination of gap and void costs. A certified position is reused only when no newly occupied slab intersects it. Unfinished or rejected batches fall back to the CPU layout.

Fixed-point coordinates are only used in the search. Returned placements are reconstructed and checked on the CPU. Run all five hardware tests under the same UUID and gate used above.

```bash
cargo test --locked --offline --release --manifest-path old/solver/Cargo.toml --features train-gap-1mm --target-dir old/solver/target/train-gap1 -- --ignored --test-threads=1 device_
```
