# Resonance solver

The web app, the [cutting-plan CLI](cutting/__main__.py) and [bench.py](../bench.py) share one Rust `nest` source tree. Start at the repository root. Run `./script/setup.sh` to install Python dependencies, build the native libraries and Rust helpers, and verify both gap settings. For the Rust binaries alone, use separate Cargo targets.

```sh
cargo build --locked --release --manifest-path solver/Cargo.toml --target-dir solver/target --bins
cargo build --locked --release --manifest-path solver/Cargo.toml --target-dir solver/target-train --bin nest --features train-gap-1mm
solver/target/release/nest --print-gap-mm        # 0
solver/target-train/release/nest --print-gap-mm  # 1
```

## Cutting plans

Default full CPU orders with free 0°/180° rotation and no extra constraints run [B911 + NFP2 and Rustification](cutting/portfolio.py) concurrently. The same scheduler serves the CLI, web and order benchmark. Each solver receives 16 distinct physical cores. A 64-core host processes two orders at once, a 32-core host processes one. Queuing does not consume the per-order budget. Both workers use the same monotonic deadline and the independent checker ranks valid plans by utilization.

Run `./script/portfolio.sh` to rebuild the two CPU engines. The Rustification build extracts commit `4871fda` from local Git history. In a shallow checkout, supply an absolute `IU_RUSTIFICATION_BIN` pointing to its 0 mm build at setup and runtime. B911 + NFP2 uses seed 911 and Rustification uses the requested seed (223 by default). The default benchmark budget is 90 seconds. For example, run three orders with a 60-second limit per order and verify the outputs with the following commands.

```sh
.venv/bin/python bench.py --seconds 60 --case 228 --case 232161 --case 282626 --output runs/dual-example
.venv/bin/python bench.py --audit --output runs/dual-example
```

Omit the case filters to run all 11 orders. The winning plan is in each order’s `result.json`. Its `record.json` includes the CPU allocation, elapsed time, checked scores, errors and winner. For one order use `.venv/bin/python -m solver.cutting data/orders/IN51.json runs/IN51.json --seconds 60 --report runs/IN51-report.json`. The final report includes `portfolio` with the same selection details.

The web and CLI keep the existing [interactive Rust search](cutting/order_search.py) for budgets below 8 seconds, missing portfolio builds, fewer than 32 physical cores, an explicit `IU_NEST_BIN` override or `IU_ORDER_ENGINE=rust`. Use `bench.py --rust-only` for the original 16-core benchmark. Explicit performance profiles still measure the requested Rust build alone.

The [cutting planner](cutting/solver.py) handles GPU jobs, individual markers, edits, locks, per-piece angles, limits, fixed or set rotation, arbitrary angles and explicit periodic search. Its [C++](cutting/native/) and [Rust](cutting/native-rs/) CPU libraries are selected by `CUTTING_BACKEND=cpp` (default) or `CUTTING_BACKEND=rust`. This setting is independent of the `nest` binary. The [turn helper](src/bin/turn.rs) supports arbitrary-angle search. See the [backend comparison guide](../docs/rustification.md).

## Periodic cutting

[Periodic search](cutting/periodic/) uses the same CLI, order model and independent checker as ordinary cutting. For a free CPU order without limits, presets or edits, pass an explicit periodic option such as `--save-bands runs/bands.jsonl` and build `strip` first. Use a new output file. See the [offline commands and results](https://github.com/phucvo-nino-nvd/marker-making/blob/29091af/README.md#periodic-cutting-for-large-orders).

| Active code | Purpose |
|---|---|
| [pricing.py](cutting/periodic/pricing.py) and [price.rs](src/bin/strip/price.rs) | Generate bands from checked markers and dual prices, with optional JSONL reuse. |
| [selection.py](cutting/periodic/selection.py) | Choose whole repetitions and price the exact remaining demand with either R5 or R6 seam costs. |
| [assembly.py](cutting/periodic/assembly.py) and [ring.rs](src/bin/strip/ring.rs) | Check adjacent copies, repack conflicts and leftovers, then choose cuts and orientations against the occupied fabric frontier. |
| [squeeze.py](cutting/periodic/squeeze.py) | Shorten joins while preserving the piece inventory. |

The production build uses one Rust helper derived from ring7. The earlier ring1–6 copies, standalone pricing prototypes, sweep scripts, debug traces, host CPU lists and pickle caches stay outside the build. B2 and B3 still serve other order configurations. No experimental runner or archived solution is needed for a new input.

Run `python -m unittest discover -s test -p 'test_periodic.py'` after building the release helper. The final checker always sees original outlines, including when native search uses inward offsets.

## Fixed-sheet nesting (IU v27)

Source imported from [vonhatbao2205/iu-hackathon-2026 at 05518b1](https://github.com/vonhatbao2205/iu-hackathon-2026/tree/05518b1c93c27a2f581177d828eefbf2e8baa92a/solver).
The [earlier v27 manifest](https://github.com/phucvo-nino-nvd/marker-making/blob/4871fda5e9a1fc1fdae55e99ab973da59c1080fa/old/solver/Cargo.toml) declared MIT. The [current manifest](Cargo.toml) points to the repository license.
The team's original solver code is covered by the [Resonance Proprietary License](../LICENSE).
Keep the patched copies of
[Sparrow](vendor/sparrow/LICENSE) (MIT) and [jagua-rs](vendor/jagua-rs/LICENSE)
(MPL-2.0) with their licenses and patch notes.

After setup, activate the Python environment. Use fresh output paths.

```sh
python -m solve data/train/set_000068.json /tmp/iu-68.json --seed 223
python bench.py train 20 2 --time-limit 110 --seed 223
python -m perf.speedup train baseline --count 20 --threads 2 --seconds 110 --seed 223 --output runs/train-01
```

The [sheet launcher](../solve.py) defaults to two threads, seed 1 and 110 seconds. It passes input paths directly to Rust. Python callers can also pass a dictionary to `solve()`. Keep input and output paths separate.

`bench.py train` takes the case count and CPU cores per job. It builds the 1 mm binary once before timing when Cargo is available. Set `IU_TRAIN_BIN` to an absolute path to reuse a compatible build. The paired runner uses isolated builds under `solver/target/perf` by default and excludes the eight profiling cases. See the [benchmark guide](../perf/README.md) and the [A100 guide](../docs/gpu-benchmark.md).

The internal fixed-sheet validator requires a `placements`
list and scores an empty list as zero sets. Benchmark crashes and timeouts
incur full-sheet waste even if an earlier checkpoint is valid.

Edit [src/engine.rs](src/engine.rs) for placement, growth and compression,
and [src/main.rs](src/main.rs) for search defaults. Run
`cargo test --locked --release --manifest-path solver/Cargo.toml` and
`PYTHONPATH=. python test/test_solver.py` after changes. Exercise the sheet launcher with
`PYTHONPATH=. python test/test_v27.py`. Run
`PYTHONPATH=. python test/test_checker.py` for the scoring rules.

From the project root, run `./script/build.sh` to create the 1 mm sheet executable `solver/bin/nest`.
On Linux x86-64 the script builds `solver/bin/nest-static` with musl and
mimalloc and installs a copy as `solver/bin/nest`. This build requires rustup,
a musl compiler, CMake, curl and binutils.
