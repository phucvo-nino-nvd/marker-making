# Resonance solvers

[Cutting plans](cutting/) use Python and a C++ library in [cutting/native/](cutting/native/). See the [order workflow](https://github.com/phucvo-nino-nvd/marker-making/blob/29091af/README.md#cutting-plans) for build and run commands.

## Periodic cutting

[Periodic search](cutting/periodic/) uses the same CLI, order model and independent checker as ordinary cutting. See the [offline commands and results](https://github.com/phucvo-nino-nvd/marker-making/blob/29091af/README.md#periodic-cutting-for-large-orders).

| Active code | Purpose |
|---|---|
| [pricing.py](cutting/periodic/pricing.py) and [price.rs](src/bin/strip/price.rs) | Generate bands from checked markers and dual prices, with optional JSONL reuse. |
| [selection.py](cutting/periodic/selection.py) | Choose whole repetitions and price the exact remaining demand with either R5 or R6 seam costs. |
| [assembly.py](cutting/periodic/assembly.py) and [ring.rs](src/bin/strip/ring.rs) | Check adjacent copies, repack conflicts and leftovers, then choose cuts and orientations against the occupied fabric frontier. |
| [squeeze.py](cutting/periodic/squeeze.py) | Shorten joins while preserving the piece inventory. |

The production build uses one Rust helper derived from ring7. The earlier ring1–6 copies, standalone pricing prototypes, sweep scripts, debug traces, host CPU lists and pickle caches stay outside the build. B2 and B3 still serve other order configurations. No experimental runner or archived solution is needed for a new input.

Run `python -m unittest discover -s test -p 'test_periodic.py'` after building the release helper. The final checker always sees original outlines, including when native search uses inward offsets.

## Fixed-sheet nesting

Source imported from [vonhatbao2205/iu-hackathon-2026 at 05518b1](https://github.com/vonhatbao2205/iu-hackathon-2026/tree/05518b1c93c27a2f581177d828eefbf2e8baa92a/solver).
The team's original solver code is covered by the [Resonance Proprietary License](../LICENSE).
Keep the patched copies of
[Sparrow](vendor/sparrow/LICENSE) (MIT) and [jagua-rs](vendor/jagua-rs/LICENSE)
(MPL-2.0) with their licenses and patch notes.

From the project root, with the Python environment activated and Rust installed,
run these commands to build, solve, check and benchmark.

```sh
cargo build --locked --release --manifest-path solver/Cargo.toml
./solver/target/release/nest data/train/set_000068.json /tmp/iu-68.json --time-limit 110 --threads 2 --seed 223
python bench.py train 20 2 --time-limit 110 --seed 223
```

Use separate input and output paths when running `nest` directly.
`bench.py` builds the solver once before timing when Cargo is available.
The two positional arguments select the number of cases and CPU cores per job.
Each solver uses as many threads as cores assigned to its job.
The internal fixed-sheet validator requires a `placements`
list and scores an empty list as zero sets. Benchmark crashes and timeouts
incur full-sheet waste even if an earlier checkpoint is valid.

Edit [src/engine.rs](src/engine.rs) for placement, growth and compression,
and [src/main.rs](src/main.rs) for search defaults. Run
`cargo test --locked --release --manifest-path solver/Cargo.toml` and
`PYTHONPATH=. python test/test_solver.py` after changes. Run
`PYTHONPATH=. python test/test_checker.py` for the scoring rules.

From the project root, run `./script/build.sh` to create `solver/bin/nest`.
On Linux x86-64 the script builds `solver/bin/nest-static` with musl and
mimalloc and installs a copy as `solver/bin/nest`. This build requires rustup,
a musl compiler, CMake, curl and binutils.
