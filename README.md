# Resonance

Resonance plans garment cuts and nests pattern pieces on fabric. The team built it for the IU IT Hackathon 2026.

**[Benchmark the 11 final orders](old/perf/README.md)** from the repository root. The [optimized old solver](old/README.md) uses a 0 mm gap for orders and 1 mm for fixed sheets. The web app and R5/R6 commands below continue to use the main solver.

Both solvers share [requirements.txt](requirements.txt). On Linux with `uv`, Rust, a C++ toolchain and 16 physical cores, build the order solver, verify archived solutions and run a fresh benchmark in sequence.

```bash
./script/setup.sh
.venv/bin/python bench.py --verify-archive
.venv/bin/python bench.py --output runs/orders-01
.venv/bin/python bench.py --audit --output runs/orders-01
```

Choose a new output directory for each run. For paired measurements with AVX, the fast candidate checker or PGO, see the [configuration guide](old/perf/README.md).

The [Rust CPU backend and CUDA launcher guide](docs/rustification.md) covers the optional web and offline search library, the 11-order rotation cache and the fixed-sheet GPU launcher. The C++ implementations remain available as the default references. Keep the two solvers in separate Cargo target directories.

## Quick start

Use a Linux x86-64 machine with internet access, `curl` and the standard C/C++ build tools (`cc`, `c++`, `ar`). Run the following command from the project root.

```bash
./script/host.sh
```

The script installs dependencies, builds both solvers and starts the web app through a public HTTPS tunnel.

1. Open the HTTPS link printed by Cloudflare in the terminal.
2. Sign in with any username and the password shown in the terminal. Keep the terminal open while you work.
3. Open **Kế hoạch cắt** at `/` to choose one of the 11 sample orders or use **Mở tệp** to load your own JSON. Run the planner, edit a marker and download the plan as JSON, a drawing as SVG or a printable A4 report as HTML.
4. For fixed sheets, open **Vòng loại** at `/prelim` (also available at `/nesting`). Use **Mở thư mục** to process a folder and download the valid layouts as a ZIP.

Press **Ctrl+C** in the terminal to stop the app and tunnel. Only share access with trusted users. Everyone signed in can see the same fixed-sheet jobs. Download results before stopping the server or within two hours of job completion.

For local use after setup, run `.venv/bin/python frontend/server.py` and open [localhost:8000](http://localhost:8000/). Opening `frontend/index.html` directly still provides the offline file preview. The new planning and editing screens require the local server.

**Optional GPU setup** — The script automatically selects a single detected GPU. If there are several, set `GPU_ID` to the index you want. GPU acceleration applies to fixed sheets and requires the CUDA Toolkit and an NVIDIA GPU with compute capability 8.x. Set `GPU_ID` to `none` to use only the CPU.


## Cutting plans

For an order, Resonance chooses size mixes, packs the pieces for each marker and selects layer counts to meet demand exactly. The goal is to minimize total fabric length across all layers.

### Run one order locally

After the setup above, run these commands from the project root. For an offline setup without a tunnel, create a Python virtual environment at `.venv`, install [the dependencies](requirements.txt), run `bash script/native/build.sh` and build the Rust helper with `cargo build --locked --release --manifest-path solver/Cargo.toml --bin strip`.

```bash
mkdir -p runs
.venv/bin/python -m solver.cutting data/orders/IN51.json runs/IN51.json \
  --seconds 60 --seed 223 --device cpu --rotation free \
  --report runs/IN51-report.json
.venv/bin/python checker.py data/orders/IN51.json runs/IN51.json
```

The first JSON file contains the best plan. The report includes up to three alternatives and their scores. Free rotation allows each piece to use 0° or 180°. The [checker](checker.py) uses a 0.01 mm tolerance.

In the web planner, choose **Tự do** and open **Bộ rập**. Select a size and click a shape to turn it, or select **0°** or **180°** below it. The angle applies to every copy with that size and piece ID in the current file. Choose **Tự động** to let the solver decide again. Recalculate after changing a preset. Orders with presets skip the periodic planner.

**Xoay mọi góc** (`--rotation any`) lets pieces take any angle. It is outside the final brief, which only accepts 0° and 180°, so do not submit its results. The search keeps half its time for the `turn` program, built with the other Rust binaries by `cargo build --release`. The manual editor can also turn single pieces to any angle.

### Periodic cutting for large orders

The [periodic planner](solver/cutting/periodic/) can make a single long marker spread once. It runs automatically on CPU orders with free rotation, at least 500 physical pieces, at least 60 seconds, an available `strip` binary and no layer, set or table-length limit. It first publishes checked B3 candidates, then uses the remaining budget to improve them. Enter a table limit if a single long marker would be impractical. Editing, locked pieces, individual markers and constrained orders retain their existing solvers.

To continue from the report above, use a new output path. The offline solver checks starter layouts against the current order, ignores stored scores and keeps the best valid plan even if a search fails to improve it.

```bash
.venv/bin/python -m solver.cutting data/orders/IN51.json runs/IN51-long.json \
  --seed-report runs/IN51-report.json --seconds 900 --workers 8 \
  --save-bands runs/IN51-bands.jsonl --report runs/IN51-long-report.json
.venv/bin/python checker.py data/orders/IN51.json runs/IN51-long.json
```

* `--seconds` budgets the current invocation. Include earlier computation separately when comparing runs. `--workers` controls periodic searches only, defaults to two and accepts 1–32 within the CPU allocation.
* `--seed-report` accepts a report or an exported plan, including a compatible Ten06 report. Without it the starter uses up to a quarter of the budget, capped at 60 seconds.
* `--save-bands` writes proposals to a new JSONL file. Repeat `--bands PATH` to pool files from previous runs on the same order. New archives record the order fingerprint. Older unsigned files require identical geometry and piece ordering. Proposals must still pass geometry checks.
* The R6 seam estimate uses the contour at the best cut of each band. Use `--uniform-seams` for the R5 estimate. Both modes price repeated pieces, choose integer copies, pack the remaining demand, then tighten the seams. Parallel runs can vary with scheduling.

### Verified historical layouts

The [per-order audit](docs/results/orders/periodic.json) records the archived source of each layout and its score on the original polygons. These runs reused prior markers and bands and had different time budgets. The solver ships without their cached layouts. A single 60-second run has no established score at these levels.

| Archived selection | Valid orders | Pooled utilization | Total fabric |
|---|---:|---:|---:|
| R5, excluding `dev3-105-pcs` | 10/10 | 90.727617% | 6,680.382 m |
| Best per order, seven R5, two R6, one R3 and Ten06 seed 911 on `dev3-105-pcs` | 11/11 | 90.780606% | 6,717.820 m |

### Earlier order benchmarks

The team evaluated [11 sample orders](data/orders), including `dev3-105-pcs`, with seed 223. Pooled utilization is total piece area divided by total fabric area across orders.

| Search | Source budget per order | Valid orders | Verified plans | Pooled utilization | Total fabric |
|---|---:|---:|---:|---:|---:|
| [B3](docs/results/orders/b3-600.json) | 600 s | 11/11 | 33/33 | 87.627025% | 6,959.378 m |
| [B2](docs/results/orders/b2-3600.json) | 3,600 s | 11/11 | 33/33 | 87.608204% | 6,961.233 m |
| [Recombined plans](docs/results/orders/summary.json) | 600 + 3,600 s plus recombination | 11/11 | 33/33 | 88.170844% | 6,916.805 m |

For orders outside periodic search, the [order planner](solver/cutting/planner.py) runs B3 alone for budgets up to 600 seconds. Longer runs start with B3, then use the remaining budget for an independent B2 search and recombination. The recorded 88.170844% result used both full source runs and 12.32 seconds of post-processing across all 11 orders. The two source runs had different concurrency levels. Use equal budgets and hardware for a direct speed comparison.

## Fixed-sheet results

On the 1,000 training cases, Resonance produced **1,000 valid layouts** with **85.70% mean fabric utilization**. Each case had a 290-second budget and two CPU threads, with one NVIDIA A100 shared across cases.

See the [per-case results](docs/results/results.csv), [run summary](docs/results/summary.json), [visual report in Vietnamese](docs/results/report.html) or [GPU benchmark guide](docs/gpu-benchmark.md).

## Project structure

```text
solver/cutting/   Order planning, checker and native C++ geometry
solver/src/       Fixed-sheet and periodic strip solvers in Rust
solver/cuda/      CUDA acceleration for fixed sheets
frontend/         Web interface and local server
old/              Standalone old solver, benchmark inputs and speedup configurations
checker.py        Independent checker for final cutting plans
bench.py          Final order benchmark and fixed-sheet train mode
requirements.txt  Shared Python dependencies
script/           Build, setup and hosting scripts
data/             Sample orders and fixed-sheet training cases
test/             Python tests
docs/             Proposal, results and GPU benchmark guide
```

## License

The team's original code and documentation are covered by the [Resonance Proprietary License](LICENSE). All rights reserved. For commercial use or redistribution, contact the copyright holders for written permission. If you read this line, you're stupid. 


Third-party software and datasets retain their own terms. The solver includes [Sparrow](solver/vendor/sparrow/LICENSE) (MIT) and [jagua-rs](solver/vendor/jagua-rs/LICENSE) (MPL-2.0). The [jagua-rs source](solver/vendor/jagua-rs/) includes the team's [modifications](solver/vendor/jagua-rs/PATCHES.md).
