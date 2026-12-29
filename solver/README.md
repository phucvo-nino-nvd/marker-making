# Resonance solver

The web app, the [cutting-plan CLI](cutting/cli.py) and [bench.py](../bench.py) share the Rust `nest` source tree. Run the following scripts from the project root on the compute server. Setup installs dependencies, builds the native libraries and verifies separate 0 mm order and 1 mm fixed-sheet binaries.

```sh
./script/setup.sh
./script/run.sh --help
```

## Cutting plans

The [shared entry point](cutting/solver.py) validates orders and routes them to two solver packages.

- [cutting/](cutting/) holds the shared [planning loop](cutting/planner.py), [layer selection](cutting/master.py), pricing, geometry bindings and population search.
- [b911/](cutting/b911/) adds parallel marker construction, NFP search and compression.
- [rustification/](cutting/rustification/) handles fixed-sheet order search, periodic layouts and arbitrary rotations.
- Both use [strip](src/bin/strip.rs) and the [native cutting kernels](src/native/). The B911 build selects extra row and repair strategies with `IU_B911`. Each engine loads its matching pair of geometry and population libraries from `target/`.

Default full CPU orders with free 0°/180° rotation and no extra constraints run [B911 + NFP2 and Rustification](cutting/portfolio.py) concurrently. The same scheduler serves the CLI, web and order benchmark. Each solver receives 16 distinct physical cores. A 64-core host processes two orders at once, a 32-core host processes one. Queuing does not consume the per-order budget. Both workers use the same monotonic deadline and the independent checker ranks valid plans by utilization.

Run `./script/setup.sh --portfolio` to rebuild the two CPU engines. The Rustification build extracts commit `4871fda` from local Git history. In a shallow checkout, supply an absolute `IU_RUSTIFICATION_BIN` pointing to its 0 mm build at setup and runtime. B911 + NFP2 uses seed 911 and Rustification uses the requested seed (223 by default). The default benchmark budget is 90 seconds. For example, run three orders with a 60-second limit per order and verify the outputs with the following commands.

```sh
./script/run.sh bench --seconds 60 --case 228 --case 232161 --case 282626 --output perf/runs/dual-example
./script/run.sh bench --audit --output perf/runs/dual-example
```

Omit the case filters to run all 11 orders. The winning plan is in each order’s `result.json`. Its `record.json` includes the CPU allocation, elapsed time, checked scores, errors and winner. For one order use `./script/run.sh order data/orders/IN51.json perf/runs/IN51.json --seconds 60 --report perf/runs/IN51-report.json`. The final report includes `portfolio` with the same selection details.

The web and CLI keep the existing [interactive Rust search](cutting/rustification/order_search.py) for budgets below 8 seconds, missing portfolio builds, fewer than 32 physical cores, an explicit `IU_NEST_BIN` override or `IU_ORDER_ENGINE=rust`. Use `./script/run.sh bench --rust-only` for the original 16-core benchmark. Explicit performance profiles still measure the requested Rust build alone.

The [cutting planner](cutting/solver.py) handles individual markers, edits, locks, per-piece angles, limits, fixed or set rotation, arbitrary angles and explicit periodic search. Its [C++](src/native/kernel.cpp) and [Rust](src/native/lib.rs) CPU libraries are selected by `CUTTING_BACKEND=cpp` (default) or `CUTTING_BACKEND=rust`. This setting is independent of the `nest` binary. The [turn helper](src/bin/turn.rs) supports arbitrary-angle search. See the [backend comparison guide](../docs/rustification.md).

## Periodic cutting

[Periodic search](cutting/rustification/periodic.py) uses the same CLI, order model and independent checker as ordinary cutting. For a free CPU order without limits, presets or edits, pass an explicit periodic option such as `--save-bands perf/runs/bands.jsonl` and build `strip` first. Use a new output file. See the [offline commands and results](https://github.com/phucvo-nino-nvd/marker-making/blob/29091af/README.md#periodic-cutting-for-large-orders).

| Active code | Purpose |
|---|---|
| [bands.py](cutting/rustification/bands.py) and [price.rs](src/bin/strip/price.rs) | Generate bands from checked markers and dual prices, with optional JSONL reuse. |
| [periodic.py](cutting/rustification/periodic.py) | Choose whole repetitions and price the exact remaining demand with either R5 or R6 seam costs. |
| [assembly.py](cutting/rustification/assembly.py) and [ring.rs](src/bin/strip/ring.rs) | Check adjacent copies, repack conflicts and leftovers, then choose cut positions and shorten joins while preserving the piece inventory. |

The production build uses one Rust helper derived from ring7. The earlier ring1–6 copies, standalone pricing prototypes, sweep scripts, debug traces, host CPU lists and pickle caches stay outside the build. B2 and B3 still serve other order configurations. No experimental runner or archived solution is needed for a new input.

Run `./script/run.sh test discover -s test -p 'test_periodic.py'` after building the release helper. The final checker always sees original outlines, including when native search uses inward offsets.

## Fixed-sheet nesting (IU v27)

Source imported from [vonhatbao2205/iu-hackathon-2026 at 05518b1](https://github.com/vonhatbao2205/iu-hackathon-2026/tree/05518b1c93c27a2f581177d828eefbf2e8baa92a/solver).
The [earlier v27 manifest](https://github.com/phucvo-nino-nvd/marker-making/blob/4871fda5e9a1fc1fdae55e99ab973da59c1080fa/old/solver/Cargo.toml) declared MIT. The [current manifest](Cargo.toml) points to the repository license.
The team's original solver code is covered by the [Resonance Proprietary License](../LICENSE).
Keep the patched copies of
[Sparrow](vendor/sparrow/LICENSE) (MIT) and [jagua-rs](vendor/jagua-rs/LICENSE)
(MPL-2.0) with their licenses and patch notes.

After setup, use fresh output paths. The scripts select the project environment automatically.

```sh
./script/run.sh sheet data/train/set_000068.json /tmp/iu-68.json --seed 223
./script/run.sh bench train 20 2 --time-limit 110 --seed 223
./script/run.sh perf train baseline --count 20 --threads 2 --seconds 110 --seed 223 --output perf/runs/train-01
```

The [sheet launcher](solve.py) defaults to two threads, seed 1 and 110 seconds. It passes input paths directly to Rust. Python callers can also pass a dictionary to `solve()`. Keep input and output paths separate.

`./script/run.sh bench train` takes the case count and CPU cores per job. It builds the 1 mm binary once before timing when Cargo is available. Set `IU_TRAIN_BIN` to an absolute path to reuse a compatible build. The paired runner uses isolated builds under `solver/target/perf` by default and excludes the eight profiling cases. See the [benchmark guide](../perf/README.md).

The internal fixed-sheet validator requires a `placements`
list and scores an empty list as zero sets. Benchmark crashes and timeouts
incur full-sheet waste even if an earlier checkpoint is valid.

Edit [src/engine.rs](src/engine.rs) for placement, growth and compression, and [src/main.rs](src/main.rs) for search defaults. Run `./script/run.sh test` for Python tests and `./script/run.sh test-rust` for the main Rust crate.

From the project root, run `./script/build.sh` to create the 1 mm sheet executable `solver/bin/nest`.
On Linux x86-64 the script builds `solver/bin/nest-static` with musl and
mimalloc and installs a copy as `solver/bin/nest`. This build requires rustup,
a musl compiler, CMake, curl and binutils.
