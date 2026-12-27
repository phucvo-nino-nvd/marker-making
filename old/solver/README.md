# IU v27

Source imported from [vonhatbao2205/iu-hackathon-2026 at 05518b1](https://github.com/vonhatbao2205/iu-hackathon-2026/tree/05518b1c93c27a2f581177d828eefbf2e8baa92a/solver).
The `nest` manifest declares MIT. Keep the patched copies of
[Sparrow](vendor/sparrow/LICENSE) (MIT) and [jagua-rs](vendor/jagua-rs/LICENSE)
(MPL-2.0) with their licenses and patch notes.

From `old/` on the main branch, with the Python environment activated and Rust installed,
run these commands to build, solve, check and benchmark.

```sh
cargo build --locked --release --manifest-path solver/Cargo.toml --features train-gap-1mm --target-dir solver/target/train-gap1
python solve.py data/train/set_000068.json /tmp/iu-68.json --seed 223
python checker.py data/train/set_000068.json /tmp/iu-68.json
python bench.py 20 2 --time-limit 110 --seed 223
```

Both Python entry points build the native `solver/target/train-gap1/release/nest` automatically
when Cargo is available. Prebuild before timed runs. The benchmark builds once
before scheduling jobs and sets the v27 thread count to the cores per job.
Standalone v27 defaults to two threads, seed 1 and 110 seconds.
The CLI passes the input path directly to Rust. Python callers can also pass
a dictionary to `solve()`. The independent checker requires a `placements`
list and scores an empty list as zero sets. Benchmark crashes and timeouts
incur full-sheet waste even if an earlier checkpoint is valid.

Edit [src/engine.rs](src/engine.rs) for placement, growth and compression,
and [src/main.rs](src/main.rs) for search defaults. Run
`cargo test --locked --release --manifest-path solver/Cargo.toml` and
`PYTHONPATH=. python test/test_v27.py` after changes. Run
`PYTHONPATH=. python test/test_checker.py` for the scoring rules.

For the separate Linux x86-64 submission build, `./solver/build_static.sh`
produces `solver/bin/nest-static` with musl and mimalloc. It requires rustup,
a musl compiler, CMake, curl and binutils.
