# Resonance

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

You need Linux, Python 3.12 or newer, a C compiler and a recent stable [Rust toolchain](https://rustup.rs/). No GPU is required.

```bash
# Install the Python packages and build the solver
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cargo build --locked --release --manifest-path solver/Cargo.toml

# Solve one case for up to 10 seconds, then check the layout
mkdir -p runs
./solver/target/release/nest data/train/set_000068.json runs/solution.json \
  --time-limit 10 --threads 2 --seed 223
python checker.py data/train/set_000068.json runs/solution.json
```

The checker prints `"valid": true` along with the number of sets (`n`), the wasted area in mm² (`WA`) and the utilization as a ratio from 0 to 1.

## Usage

### Command line

```text
nest <instance.json> <solution.json> [options]
```

| Option | Default | Description |
| --- | --- | --- |
| `--time-limit SEC` | `110` | Time budget in seconds |
| `--threads N` | Available CPUs, up to 8 | Number of worker threads |
| `--seed N` | `1` | Random seed |
| `--log FILE` | | Write the log to a file |
| `-v` | | Verbose logging |

The best valid layout found so far is always kept on disk. The solver may finish before the time limit.

### Web interface

```bash
python frontend/server.py
```

Open <http://localhost:8000> in a browser, add one or more input files and choose **Run**. **Download submission** saves the finished layouts. Set `PORT` to use another port. The server has no user accounts and is meant for local use only.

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

The search builds on [Sparrow](https://arxiv.org/abs/2509.13329) and the jagua-rs collision engine. In CUDA builds, the GPU evaluates additional placements and compressions. If it is busy or unavailable, the search continues on the CPU.

## Project structure

```text
solver/        Rust solver, CUDA kernels and vendored libraries
frontend/      Web interface and local server
checker.py     Independent layout checker
bench.py       Benchmark runner
data/          1,000 training cases and their description
test/          Python tests
docs/          Proposal, results and GPU benchmark guide
```

## Tests

```bash
PYTHONPATH=. python test/test_checker.py
PYTHONPATH=. python test/test_solver.py
cargo test --locked --release --manifest-path solver/Cargo.toml
```

## Licenses and credits

The solver's Cargo manifest declares the MIT license. Its base was imported from [iu-hackathon-2026](https://github.com/vonhatbao2205/iu-hackathon-2026). The vendored libraries keep their own licenses: [Sparrow](solver/vendor/sparrow/LICENSE) (MIT) and [jagua-rs](solver/vendor/jagua-rs/LICENSE) (MPL-2.0).
