# GPU benchmark guide

Run the 300-second fixed-sheet benchmark on an NVIDIA A100 with the unified Rust source tree. These 1,000 cases require the **1 mm train build**. The 11 cutting orders have a [separate 0 mm workflow](../perf/README.md). For an introduction to the project and a CPU quick start, see the [README](../README.md). Run all commands from the project root unless stated otherwise.

The historical result below comes from **`7a55fff`** on the `gpu/iu-hybrid` branch. That run used **290 seconds** of the **300-second limit per case**, with seed `223`, 2 CPU threads per case and one shared 80 GB A100. Recheck performance when the source, compiler, launcher or kernel settings change.

| Mean fabric utilization | Total wasted area (WA) | Complete sets | Valid cases |
| ---: | ---: | ---: | ---: |
| **85.6973%** | 1,287,244,001.14 mm² | 19,884 | 1,000/1,000 |

The GPU tries many ways to place and compress the pieces. Before saving an improved solution, the CPU checks piece counts, fabric bounds and the minimum 1 mm gap on the original geometry in `f64`. When the GPU is busy or unavailable, the solver keeps searching on the CPU. Results can vary with machine load and with when each process gets access to the GPU.

## 1. Prepare the environment

Run all steps in the same Bash session on Linux x86-64. On macOS, connect over SSH to a Linux machine with an A100 to run the GPU build.

Go to the project directory containing `solver/build.rs`, `solver/cuda/slots.cu`, `bench.py` and `data/train/`. You need Rust/Cargo, a C++17 compiler, `ar`, `taskset`, GNU `timeout` and [uv](https://docs.astral.sh/uv/). The GPU build also needs the CUDA Toolkit and an NVIDIA driver.

The measured environment used Rust 1.100.1, Python 3.14, CUDA 12.8 and NVIDIA driver 580.82.07. The first setup may need network access to download packages.

```bash
export PATH="$HOME/.cargo/bin:$PATH"
test -x .venv/bin/python || uv venv --python 3.14 .venv
source .venv/bin/activate
uv pip install --python .venv/bin/python -r requirements.txt
cargo fetch --locked --manifest-path solver/Cargo.toml --target x86_64-unknown-linux-gnu
export IU_CUDA_GATES="$PWD/runs/gpu-gates"
export IU_TRAIN_BIN="$PWD/solver/target-train/release/nest"
```

## 2. Build the GPU version

If the machine only has a CPU, skip to [Running on CPU only](#running-on-cpu-only). The GPU version is compiled for the `sm_80` architecture. Change `CUDA_HOME` if CUDA is installed elsewhere. The commands below use the C++ launcher and disable the optional slots cache. See the [Rust launcher comparison](rustification.md) for the other variants. `IU_TRAIN_BIN` pins the benchmark to the binary built here, so run the build again after changing flags.

```bash
export PATH="$HOME/.cargo/bin:$PATH"
export CUDA_HOME=/usr/local/cuda-12.8 IU_CUDA=1 CARGO_NET_OFFLINE=true
export IU_CUDA_LAUNCHER=cpp IU_CUDA_CACHE=0
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
ls solver/build.rs solver/cuda/slots.cu "$CUDA_HOME/bin/nvcc" &&
  cargo build --locked --offline --release --manifest-path solver/Cargo.toml \
    --target-dir solver/target-train --bin nest --features train-gap-1mm &&
  "$IU_TRAIN_BIN" --print-gap-mm  # must print 1
```

## 3. Select a GPU and test CUDA

Run `nvidia-smi` to list the available GPUs. Pick one with free capacity and set `gpu_id` to its physical ID. The reference run used GPU `0`.

```bash
gpu_id=0
nvidia-smi -i "$gpu_id" --query-gpu=index,name,uuid,memory.free,utilization.gpu --format=csv
uuid=$(nvidia-smi -i "$gpu_id" --query-gpu=uuid --format=csv,noheader)
export CUDA_VISIBLE_DEVICES="$uuid" IU_CUDA_UUID="$uuid" CUDA_DEVICE_ORDER=PCI_BUS_ID
mkdir -p "${IU_CUDA_GATES:?Run step 1 first}" && touch "$IU_CUDA_GATES/0"
cargo test --locked --offline --release --manifest-path solver/Cargo.toml \
  --target-dir solver/target-train --bin nest --features train-gap-1mm \
  -- --ignored --test-threads=1 device_
```

Confirm that the result is **`8 passed`** before benchmarking. If you see `0 tests`, recheck `IU_CUDA=1` and the source directory. Both UUID variables must contain the same full UUID in the form `GPU-…`. All processes share the lock file `$IU_CUDA_GATES/0`, so only one process calls the GPU at a time. The `0` in the filename is the lock index and is unrelated to the GPU ID.

## 4. Solve one case and check the result

Set `input` to the JSON file you want to solve. The solver runs offline. Each run creates a new directory to keep its solution and log separate.

```bash
input=data/train/set_000068.json
mkdir -p runs
out=$(mktemp -d runs/example.XXXXXXXX)
echo "$out"
test "$("$IU_TRAIN_BIN" --print-gap-mm)" = 1 &&
timeout 300s "$IU_TRAIN_BIN" --time-limit 290 --seed 223 --threads 2 -v \
  "$input" "$out/solution.json" 2>"$out/solver.log" &&
  python - "$input" "$out/solution.json" <<'PY'
import json, sys
from pathlib import Path
from solver._sheet import check_file

result = check_file(json.loads(Path(sys.argv[1]).read_bytes()), sys.argv[2])
print(json.dumps(result))
raise SystemExit(0 if result["valid"] else 1)
PY
```

The checker should return `"valid": true`. The `n` field is the number of complete sets, `WA` is the wasted fabric area in mm² and `utilization` is a ratio from 0 to 1. A `[SLOT] code=0` or `[CUDA] n=` line in `solver.log` means a GPU computation completed. Some cases use only the CPU.

## 5. Benchmark all 1,000 cases

By default, `bench.py train` rejects budgets above 120 seconds. The command below sets a limit of **300 seconds per case** for this benchmark process only, matching the `7a55fff` run. The `--time-limit 290` argument gives the solver 290 seconds. The fixed-sheet runner uses the internal 1 mm validator.

```bash
python -u - 1000 2 --time-limit 290 --seed 223 <<'PY'
from pathlib import Path
import bench

files = sorted(Path("data/train").glob("set_*.json"))
if [p.name for p in files] != [f"set_{i:06d}.json" for i in range(1000)]:
    raise SystemExit("Expected all 1,000 cases from set_000000.json to set_000999.json")
bench.TIME_LIMIT = 300
bench.train()
PY
```

The benchmark divides the available CPUs into groups of 2 threads. The reference run used 128 logical CPUs, giving 64 processes that shared one GPU lock, and took about 77 minutes 30 seconds. Each run saves `command.json`, `results.csv`, solutions and logs in `runs/<timestamp>/`.

Verify that there are **1,000 `SUCCESS` rows** and no `TIMEOUT`, `CRASH` or `INVALID`. Compute the fabric utilization percentage as `100 × (1 − total WA / 9,000,000,000)` from the raw `WA` column. The `utilization` column is already rounded per case.

## Running on CPU only

The current CPU build also evaluates batched placements, compression and repair. Look for `[SLOT-CPU]` and `[CPU]` in verbose logs. These trials run only when a suitable layout and enough time remain. The A100 results above were measured on commit `7a55fff` and do not measure this CPU implementation.

After step 1, run the block below and go straight to step 4. You can also run step 5 to benchmark the CPU version under the same time limit. Both train modes use `solver/target-train/release/nest`. To switch back to the GPU, repeat steps 2 and 3.

```bash
export PATH="$HOME/.cargo/bin:$PATH" CARGO_NET_OFFLINE=true
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
unset IU_CUDA IU_CUDA_UUID IU_CUDA_LAUNCHER IU_CUDA_CACHE
export CUDA_VISIBLE_DEVICES=""
cargo build --locked --offline --release --manifest-path solver/Cargo.toml \
  --target-dir solver/target-train --bin nest --features train-gap-1mm &&
  "$IU_TRAIN_BIN" --print-gap-mm  # must print 1
```
