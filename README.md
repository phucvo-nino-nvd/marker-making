# Resonance

**Finals integration** · [Handoff](autoresearch/HANDOFF.md) · [Rules](autoresearch/program-final.md) · [Pilot results](autoresearch/BENCHMARK_FINAL.md) · [Session prompts](autoresearch/PROMPTS.md)

The following instructions and scores describe the preliminary round. See [FINALS.md](FINALS.md) for the finals build, CLI and web interface.

A solver for garment marker making, built by the Resonance team for the IU IT Hackathon 2026. It fits as many complete sets of pattern pieces as possible onto one sheet of fabric, so less cloth goes to waste.

The solver is written in Rust and runs on an ordinary CPU, with optional CUDA acceleration. The repository also includes an independent Python checker, a benchmark runner and a web interface.

## The problem

Each input describes one garment set: a list of polygonal pieces and how many of each are needed. The fabric is 6000 × 1500 mm. A valid layout must follow these rules:

- Only complete sets count.
- Pieces may be rotated freely but never flipped.
- Pieces stay inside the fabric, at least 1 mm apart.

The goal is to maximize the number of complete sets, which minimizes the wasted area (WA).

## Results

Measured on the 1,000 training cases in `data/train/`, with a 290-second solver budget and 2 CPU threads per case, sharing one NVIDIA A100. Every layout passed the checker.

| Metric | Result |
| --- | ---: |
| Mean fabric utilization | **85.70%** |
| Best case (`set_000313`) | 92.42% |
| Complete sets | 19,884 |
| Total wasted area (WA) | 1,287,244,001 mm² |
| Valid layouts | 1,000/1,000 |
| Time per case, median | 288.6 s |
| Time per case, 95th percentile | 288.9 s |
| Time per case, maximum | 290.0 s |

Browse the [per-case results](docs/results/results.csv) or the [run summary](docs/results/summary.json). For the visual report (in Vietnamese), open `docs/results/report.html` in a browser. To reproduce this run, follow the [GPU benchmark guide](docs/gpu-benchmark.md). Results vary with the seed, time budget and machine load.

## Quick start

On Linux x86-64 with a C/C++ compiler and curl:

```bash
./host.sh
```

This installs the missing tools, builds the solver and starts the web app behind a public HTTPS address. Open the printed address, sign in with any user name and the printed password, add your input files and choose **Run**. Press Ctrl+C to stop everything.

No GPU is required. If the machine has several, choose one with `GPU_ID=0 ./host.sh`, or use `GPU_ID=none` to run on the CPU only. GPU mode needs the CUDA Toolkit and an A100-class GPU. Everyone who signs in shares one job list. More options are listed at the top of [host.sh](host.sh).

Choose **Device** and **Rotation** before each run. CPU works on every host. GPU acceleration is available when the host passes its CUDA checks. **Z** lets pieces rotate independently, **B** keeps the input orientation, and **S** lets each complete set face either 0° or 180°.

## Usage

The commands below use the solver and Python environment that `host.sh` sets up. Activate the environment first with `source .venv/bin/activate`.

### Command line

```bash
./prelim/target/release/nest data/train/set_000068.json solution.json --time-limit 10
python checker.py data/train/set_000068.json solution.json
```

The checker reports whether the layout is valid, the number of sets (`n`), the wasted area in mm² (`WA`) and the utilization from 0 to 1.

| Option | Default | Description |
| --- | --- | --- |
| `--time-limit SEC` | `110` | Time budget in seconds |
| `--threads N` | Available CPUs, up to 8 | Number of worker threads |
| `--seed N` | `1` | Random seed |
| `--rotation MODE` | `free` | `free` (Z), `fixed` (B) or `set` (S) |
| `--log FILE` | | Write the log to a file |
| `-v` | | Verbose logging |

The best valid layout found so far is always kept on disk. The solver may finish before the time limit.

### Benchmark

```bash
python bench.py 20 2 --time-limit 110 --seed 223
```

This runs 20 cases with 2 CPU cores each and saves the layouts, logs and `results.csv` under `runs/`. To build with CUDA and reproduce the A100 result, follow the [GPU benchmark guide](docs/gpu-benchmark.md).

## File format

**Input:** fabric size and pieces, in millimetres.

```json
{
  "L": 6000,
  "W": 1500,
  "pieces": [
    { "id": "piece0", "quantity": 2, "vertices": [[0, 0], [300, 0], [300, 200], [0, 200]] }
  ]
}
```

**Output:** one entry per placed piece, with its final coordinates on the fabric.

```json
{
  "placements": [
    { "set_id": 0, "piece_id": "piece0", "vertices": [[10, 10], [310, 10], [310, 210], [10, 210]] }
  ]
}
```

## How it works

1. **Build** a first layout by placing whole sets greedily or in rows and columns of matching pieces.
2. **Grow** it by adding another set, which makes the layout longer than the fabric.
3. **Compress** it back to the fabric length by resolving overlaps and closing gaps between pieces.
4. **Validate** the layout on the original geometry in double precision, save it if it improves on the best one, and repeat.

The search builds on [Sparrow](https://arxiv.org/abs/2509.13329) and the jagua-rs collision engine. Both modes try batches of placements, compress layouts and repair overlaps on the original outlines when the search has enough time. CPU mode splits these trials across the selected threads. GPU mode runs the batches on CUDA when the device is free. Both modes check the resulting layouts on the CPU before saving them.

## Project structure

```text
solver/        Finals order planning and C++ nesting
prelim/        Preliminary Rust solver, CUDA kernels and vendored libraries
frontend/      Web interface and local server
checker.py     Independent layout checker
bench.py       Benchmark runner
host.sh        Server setup and public tunnel
data/          1,000 training cases and their description
test/          Python tests
docs/          Proposal, results and GPU benchmark guide
```

## Tests

```bash
PYTHONPATH=. python test/test_checker.py
PYTHONPATH=. python test/test_solver.py
cargo test --locked --release --manifest-path prelim/Cargo.toml
```

## License

The team's original code and documentation are covered by the [Resonance Proprietary License](LICENSE). All rights reserved. For commercial use or redistribution, contact the copyright holders for written permission.

Third-party software and datasets retain their own terms. The solver includes [Sparrow](prelim/vendor/sparrow/LICENSE) (MIT) and [jagua-rs](prelim/vendor/jagua-rs/LICENSE) (MPL-2.0). The [jagua-rs source](prelim/vendor/jagua-rs/) includes the team's [modifications](prelim/vendor/jagua-rs/PATCHES.md).
