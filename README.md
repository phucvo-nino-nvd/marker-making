# Resonance

Resonance plans garment cuts and nests pattern pieces on fabric. The team built it for the IU IT Hackathon 2026.

## Run on a compute server

Run the scripts from the project root on a Linux server with uv, Cargo, a C++20 compiler and Git history including commit `4871fda`. Use a fresh output path for each plan.

```sh
./script/setup.sh
./script/run.sh order data/orders/IN51.json perf/runs/IN51.json --seconds 60
./script/run.sh check data/orders/IN51.json perf/runs/IN51.json
```

| Script | Purpose |
|---|---|
| `./script/setup.sh` | Install dependencies and build the solvers. Use `--native` for the specialised kernels, `--portfolio` for the two competing engines or `--train` for fixed sheets. |
| `./script/run.sh --help` | List commands for orders, B911, fixed sheets, verification, benchmarks and tests. |
| `./script/build.sh` | Package the standalone 1 mm fixed-sheet solver. |
| `./script/host.sh` | Set up the web app and open its public HTTPS tunnel. |

## Deploy the web app

On Linux x86-64 with internet access, `curl` and a C/C++ compiler (Ubuntu: `sudo apt install build-essential curl`), run this from the project root:

```bash
./script/host.sh
```

The script installs the remaining tools, builds the solvers, starts the web app and opens a public HTTPS tunnel. Open the address printed by Cloudflare and sign in with any username and the printed password. Keep the terminal open. Press **Ctrl+C** to stop everything.

Both tasks run on CPU. Set environment variables before launching, for example `PORT=8765 ./script/host.sh`.

| Variable | Default | Purpose |
|---|---|---|
| `PASSWORD` | Random | Sign-in password |
| `PORT` | `8765` | Local port |
| `TUNNEL_TOKEN` | None | Cloudflare tunnel with a fixed address. Without it, the address changes on every run |

## Benchmarks

The [web planner](solver/README.md#cutting-plans) and [order benchmark](bench.py) race B911 + NFP2 against Rustification on unrestricted 0°/180° CPU orders. Each solver gets 16 physical cores. The scheduler runs up to two orders concurrently and returns the highest-utilization valid plan per order. Run `./script/setup.sh` from a checkout containing commit `4871fda` to build the solvers. The table below records historical single-engine benchmarks. See the [benchmark profiles](perf/README.md) for `cpu-rot` and other configurations.

Utilization is piece area divided by fabric area. "Pooled" sums both areas over all files first.

| Benchmark | Build | Time per file | Valid | Mean utilization | Pooled utilization |
|---|---|---:|---:|---:|---:|
| bench11: the 11 sample orders | B911 + NFP2 and Rustification | 60 s | 11/11 | 89.2551% | 88.5381% |
| bench11: the 11 sample orders | Rustified, `4871fda` | 600 s | 11/11 | 87.93% | 87.21% |
| bench214: 100 of the 214 orders | Rustified, `4871fda` | 90 s | 100/100 | 81.49% | 83.65% |
| bench1000: fixed sheets | Preliminary round, `7a55fff` | 290 s | 1,000/1,000 | 85.70% | 85.70% |

The rustified runs used `cpu-rot` with 16 CPU cores per order. The historical bench1000 result used two CPU threads per file and a shared NVIDIA A100. It predates the CPU-only build.

### How bench214 was built

bench214 tests how well the solver generalizes beyond the 11 sample orders. The team converted public pattern datasets to the finals JSON format and fixed the selection without looking at solver scores.

| Source | Orders | What each order contains |
|---|---:|---|
| [Lectra](https://zenodo.org/records/7030786) | 100 | One set in size M at the original fabric width, with at least three piece types |
| [GarmentCodeData](https://doi.org/10.3929/ethz-b-000690432) | 100 | 105 sets in size M on 1,500 mm fabric, without seam allowance |
| [Open+Pattern](https://openpattern.io/) | 9 | Three garments in S, M, L and XL, each with the quantities of orders 228, 9968 and V3207-BLUE |
| [ESICUP](https://github.com/ESICUP/datasets/tree/main/2d_irregular) | 5 | Albano, Dagli, Shirts, Swim and Trousers, scaled to 1,500 mm fabric |

Lectra and GarmentCodeData orders come only from their test splits. Each source was sorted by the number of piece types, then pieces per set, and split into 10 equal groups. Ten orders were taken from each group in a fixed SHA-256 order, without repeating Lectra shapes or GarmentCodeData designs. Orders whose outlines needed repair or a 90° turn were skipped. Rules specific to a source, such as Lectra's fabric motifs, are not kept, so these scores are not comparable with published results.

The 100 orders measured so far are 47 from Lectra, 47 from GarmentCodeData, 4 from Open+Pattern and 2 from ESICUP.

For the A100 experiments, see the [GPU research notes](gpu_research/README.md) and [team handoff prompt](gpu_research/HANDOFF.md). The experimental kernels are opt-in.

## Project structure

```text
├── solver/                     # CPU solvers for cutting orders and fixed sheets
│   ├── cutting/                # Order planning and layer selection
│   │   ├── b911/               # B911 + NFP2 search and compaction
│   │   ├── rustification/      # Rustification search and specialised planners
│   │   ├── planner.py          # Shared search for size mixes and layouts
│   │   ├── master.py           # Select layer counts to match each size exactly
│   │   └── portfolio.py        # Run both solvers and rank valid plans
│   ├── src/                    # Rust nesting engine
│   │   ├── bin/                # Strip packing and rotation helpers
│   │   └── native/             # C++ and Rust cutting kernels
│   ├── tests/                  # Rust integration tests
│   ├── vendor/                 # Local copies of Sparrow and jagua-rs
│   ├── solve.py                # Fixed-sheet solver launcher
│   └── sheet.py                # Fixed-sheet validation and scoring
├── frontend/                   # Web interface and local server
├── perf/                       # Benchmark profiles, measurements and gap checks
├── script/                     # Project commands
│   ├── setup.sh                # Install dependencies and build the solvers
│   ├── build.sh                # Package the standalone fixed-sheet solver
│   ├── run.sh                  # Run solvers, checks, benchmarks and tests
│   └── host.sh                 # Start the web app and HTTPS tunnel
├── data/                       # Sample inputs
│   ├── orders/                 # Final-round cutting orders
│   └── train/                  # Fixed-sheet training cases
├── test/                       # Python tests
├── docs/                       # Proposal, results and benchmark guides
├── checker.py                  # Independent checker for cutting plans
├── bench.py                    # Order and fixed-sheet benchmarks
└── requirements.txt            # Shared Python dependencies
```

The [B911](solver/cutting/b911/) and [Rustification](solver/cutting/rustification/) planners share the [order model](solver/cutting/model.py), [layer selection](solver/cutting/master.py) and [native kernels](solver/src/native/). [portfolio.py](solver/cutting/portfolio.py) schedules both and ranks their checked results. To solve a [fixed sheet](solver/README.md#fixed-sheet-nesting-iu-v27), run `./script/run.sh sheet INPUT.json OUTPUT.json` from the project root. Benchmark outputs default to `perf/runs/`.

## License

The team's original code and documentation are covered by the [Resonance Proprietary License](LICENSE). All rights reserved. For commercial use or redistribution, contact the copyright holders for written permission.

Third-party software and datasets retain their own terms. The solver includes [Sparrow](solver/vendor/sparrow/LICENSE) (MIT) and [jagua-rs](solver/vendor/jagua-rs/LICENSE) (MPL-2.0). The [jagua-rs source](solver/vendor/jagua-rs/) includes the team's [modifications](solver/vendor/jagua-rs/PATCHES.md).
