# Resonance

Resonance plans garment cuts and nests pattern pieces on fabric. The team built it for the IU IT Hackathon 2026.

## Deploy the web app

On Linux x86-64 with internet access, `curl` and a C/C++ compiler (Ubuntu: `sudo apt install build-essential curl`), run this from the project root:

```bash
./script/host.sh
```

The script installs the remaining tools, builds the solvers, starts the web app and opens a public HTTPS tunnel. Open the address printed by Cloudflare and sign in with any username and the printed password. Keep the terminal open. Press **Ctrl+C** to stop everything.

Set options as environment variables, for example `GPU_ID=none PASSWORD=secret ./script/host.sh`.

| Variable | Default | Purpose |
|---|---|---|
| `PASSWORD` | Random | Sign-in password |
| `PORT` | `8765` | Local port |
| `GPU_ID` | The only GPU, if there is exactly one | GPU index, or `none` for CPU only. Required with several GPUs |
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

The rustified runs use the `cpu-rot` mode with 16 CPU cores per order and no GPU. The bench1000 run uses two CPU threads per file and one shared NVIDIA A100. The rustified build has not been run on bench1000.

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

## Project structure

```text
solver/cutting/   Order search, layer selection and specialised planners
solver/src/       Shared Rust nest engine, strip and turn helpers
solver/cuda/      CUDA acceleration for fixed sheets
frontend/         Web interface and local server
perf/             Benchmark profiles, measurements and gap checks
checker.py        Independent checker for final cutting plans
bench.py          Final order benchmark and fixed-sheet train mode
requirements.txt  Shared Python dependencies
script/           Build, setup and hosting scripts
data/             Sample orders and fixed-sheet training cases
test/             Python tests
docs/             Proposal, results and GPU benchmark guide
```

## License

The team's original code and documentation are covered by the [Resonance Proprietary License](LICENSE). All rights reserved. For commercial use or redistribution, contact the copyright holders for written permission.

Third-party software and datasets retain their own terms. The solver includes [Sparrow](solver/vendor/sparrow/LICENSE) (MIT) and [jagua-rs](solver/vendor/jagua-rs/LICENSE) (MPL-2.0). The [jagua-rs source](solver/vendor/jagua-rs/) includes the team's [modifications](solver/vendor/jagua-rs/PATCHES.md).
