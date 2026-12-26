# Resonance

Resonance plans garment cuts and nests pattern pieces on fabric. The team built it for the IU IT Hackathon 2026.

**CPU benchmark branch** · [Run the 11 orders on 22 vCPUs](phase3c/README.md) · [3C results and limitations](phase3c/RESULTS.md). Use `--mode base3b` for the control and `--mode overlap` for CPU-05. The web app keeps its existing defaults.

## Quick start

Use a Linux x86-64 machine with internet access, `curl` and the standard C/C++ build tools (`cc`, `c++`, `ar`). Run the following command from the project root.

```bash
./host.sh
```

The script installs dependencies, builds both solvers and starts the web app through a public HTTPS tunnel.

1. Open the HTTPS link printed by Cloudflare in the terminal.
2. Sign in with any username and the password shown in the terminal. Keep the terminal open while you work.
3. Drag a JSON file into the app or use **Tệp → Mở thư mục** to load a folder.

Press **Ctrl+C** in the terminal to stop the app and tunnel. Only share access with trusted users. Everyone signed in can see the same fixed-sheet jobs.

**Optional GPU setup** — The script automatically selects a single detected GPU. If there are several, set `GPU_ID` to the index you want. GPU acceleration applies to fixed sheets and requires the CUDA Toolkit and an NVIDIA GPU with compute capability 8.x. Set `GPU_ID` to `none` to use only the CPU.


## Cutting plans

For an order, Resonance chooses size mixes, packs the pieces for each marker and selects layer counts to meet demand exactly. The goal is to minimize total fabric length across all layers.

### Run one order locally

After the setup above, run these commands from the project root. For an offline setup without a tunnel, create a Python virtual environment at `.venv`, install [the dependencies](requirements.txt), run `bash solver/cutting/native/build.sh` and build the Rust helper with `cargo build --locked --release --manifest-path solver/Cargo.toml --bin strip`.

```bash
mkdir -p runs
.venv/bin/python -m solver.cutting data/orders/IN51.json runs/IN51.json \
  --seconds 60 --seed 223 --device cpu --rotation free \
  --report runs/IN51-report.json
.venv/bin/python -m solver.cutting.checker data/orders/IN51.json runs/IN51.json
```

The first JSON file contains the best plan. The report includes up to three alternatives and their scores. Free rotation allows each piece to use 0° or 180°. The [checker](solver/cutting/checker.py) uses a 0.01 mm tolerance.

### Recorded order benchmarks

The team evaluated [11 sample orders](data/orders), including `dev3-105-pcs`, with seed 223. Pooled utilization is total piece area divided by total fabric area across orders.

| Search | Source budget per order | Valid orders | Verified plans | Pooled utilization | Total fabric |
|---|---:|---:|---:|---:|---:|
| [B3](docs/results/orders/b3-600.json) | 600 s | 11/11 | 33/33 | 87.627025% | 6,959.378 m |
| [B2](docs/results/orders/b2-3600.json) | 3,600 s | 11/11 | 33/33 | 87.608204% | 6,961.233 m |
| [Recombined plans](docs/results/orders/summary.json) | 600 + 3,600 s plus recombination | 11/11 | 33/33 | 88.170844% | 6,916.805 m |

The [order planner](solver/cutting/planner.py) runs B3 alone for budgets up to 600 seconds. Longer runs start with B3, then use the remaining budget for an independent B2 search and recombination. The recorded 88.170844% result used both full source runs and 12.32 seconds of post-processing across all 11 orders. The two source runs had different concurrency levels. Use equal budgets and hardware for a direct speed comparison.

## Fixed-sheet results

On the 1,000 training cases, Resonance produced **1,000 valid layouts** with **85.70% mean fabric utilization**. Each case had a 290-second budget and two CPU threads, with one NVIDIA A100 shared across cases.

See the [per-case results](docs/results/results.csv), [run summary](docs/results/summary.json), [visual report in Vietnamese](docs/results/report.html) or [GPU benchmark guide](docs/gpu-benchmark.md).

## Project structure

```text
solver/cutting/   Order planning, checker and native C++ geometry
solver/src/       Fixed-sheet solver in Rust
solver/cuda/      CUDA acceleration for fixed sheets
frontend/         Web interface and local server
checker.py        Independent layout checker
bench.py          Benchmark runner
host.sh           Server setup and public tunnel
data/             Sample orders and fixed-sheet training cases
test/             Python tests
docs/             Proposal, results and GPU benchmark guide
```

## License

The team's original code and documentation are covered by the [Resonance Proprietary License](LICENSE). All rights reserved. For commercial use or redistribution, contact the copyright holders for written permission. If you read this line, you're stupid. 


Third-party software and datasets retain their own terms. The solver includes [Sparrow](solver/vendor/sparrow/LICENSE) (MIT) and [jagua-rs](solver/vendor/jagua-rs/LICENSE) (MPL-2.0). The [jagua-rs source](solver/vendor/jagua-rs/) includes the team's [modifications](solver/vendor/jagua-rs/PATCHES.md).
