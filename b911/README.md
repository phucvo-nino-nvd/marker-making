# B911 cutting plan solver

This is the source used for `dean-ten-batch-b911`. It runs independently of the web app. Its entry point is [run_60s.py](run_60s.py). The scheduler in [pool100.py](cutting/pool100.py) assigns five cores to exploring size mixes, four to compressing layouts and one to checking and publishing plans. The [original checker](final_checker.py) makes the final decision on every published plan.

## Build on Linux

Run the following from the repository root. Use Python 3.12, a C++17 compiler, Rust with edition 2024 support and util-linux for taskset. The reference build used GCC 13.3 and Rust 1.100.1. Build on the target machine because the population kernel uses native CPU instructions.

```bash
cd b911
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
sha256sum --check --quiet SHA256SUMS
bash build.sh
```

Cargo uses the checked-in lockfile. Once dependencies are cached, set `CARGO_NET_OFFLINE=true` to build offline. The reference run used CPU only.

## Solve one order

Set `CPUS` to a comma-separated list of ten logical CPUs assigned to the job. Choose one thread per physical core and ten distinct CPU IDs modulo 64, as required by the original scheduler. Inspect the topology with `lscpu -e=CPU,CORE,SOCKET`. If your process already has that affinity, omit `--cpus "$CPUS"`.

```bash
.venv/bin/python run_60s.py --cpus "$CPUS" ../data/orders/9968.json runs/9968
.venv/bin/python final_checker.py ../data/orders/9968.json runs/9968/result.json
```

Choose a new output directory each time. The best plan goes to `result.json` and the candidates and scores go to `report.json`. The launcher fixes seed 911, CPU, free 0°/180° rotation, original width and no extra table limits. It starts the clock before taskset and gives the worker the original 60-second budget with 1.5 seconds reserved for finalization. The watchdog stops a worker still running at 59.8 seconds. Check the exit status before scoring any output. The launcher runs one order, without the research harness's checkpoint history or profiling.

## Recorded benchmark

The original run used up to four concurrent orders on an AMD EPYC 7543, ten physical cores per order. All 11 orders and all 33 alternatives passed the independent checker. The longest order took 58.899 seconds. Pooled fabric utilization was **88.453840%**, computed from the total pattern area divided by the total fabric area of the best plan from each order. The same code at seed 223 scored 88.441477%. These are measurements from the archived runs. Parallel scheduling, CPU type and machine load can change the results.

[SHA256SUMS](SHA256SUMS) covers the 81 source and configuration files from the measured run, the original license and the 115 dependency files from the matching G06 Rust build. The reference `strip` binary had SHA-256 `399482885c0fe10654a407c0f7daaf193d695c32d95c3ef9c0bdbdb48c398c99`. Build metadata and local paths can affect binary hashes. The [Sparrow changes](solver/vendor/sparrow/PATCHES.md) include the vacancy sampler used by this build. See the [project license](LICENSE), [Sparrow license](solver/vendor/sparrow/LICENSE) and [jagua-rs license](solver/vendor/jagua-rs/LICENSE).

## Tests

```bash
.venv/bin/python -m unittest discover -s test -p 'test_*.py'
cargo test --locked --release --manifest-path solver/Cargo.toml --bin strip
```

The catalogue test reads the repository's existing `data/orders` directory and skips when it is absent. Tests use the synthetic examples and the same checker as the solver.
