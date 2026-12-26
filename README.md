# Resonance

Resonance plans garment cuts and nests pattern pieces on fabric. The team built it for the IU IT Hackathon 2026.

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


## Fixed-sheet results

On the 1,000 training cases, Resonance produced **1,000 valid layouts** with **85.70% mean fabric utilization**. Each case had a 290-second budget and two CPU threads, with one NVIDIA A100 shared across cases.

See the [per-case results](docs/results/results.csv), [run summary](docs/results/summary.json), [visual report in Vietnamese](docs/results/report.html) or [GPU benchmark guide](docs/gpu-benchmark.md).

For the A100 experiments, see the [GPU research notes](gpu_research/README.md) and [team handoff prompt](gpu_research/HANDOFF.md). The experimental kernels are opt-in.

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

The team's original code and documentation are covered by the [Resonance Proprietary License](LICENSE). All rights reserved. For commercial use or redistribution, contact the copyright holders for written permission.

Third-party software and datasets retain their own terms. The solver includes [Sparrow](solver/vendor/sparrow/LICENSE) (MIT) and [jagua-rs](solver/vendor/jagua-rs/LICENSE) (MPL-2.0). The [jagua-rs source](solver/vendor/jagua-rs/) includes the team's [modifications](solver/vendor/jagua-rs/PATCHES.md).
