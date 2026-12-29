# B911 + NFP2

The planner is based on the `nfp2-16-s911-300` experiment and B911 commit `43cc0b3`. On 16 physical CPU cores it uses six constructors, seven compressors, two NFP workers and one coordinator.

- [planner.py](planner.py) selects the parallel search or the [shared planning loop](../planner.py).
- The shared Rust [strip solver](../../src/bin/strip.rs) uses `--b911` to try placements in recently vacated areas. Both engines use [the same vendored libraries](../../vendor/).
- [dean.py](dean.py) and [tx.py](tx.py) use `libtxnfp.so` for geometry and compaction. The [native kernels](../../src/native/) build B911's libraries in `solver/target/b911/release/`.
- [nest.cpp](../../src/native/nest.cpp) is the small-marker helper from the TesseraX-based `compare300-nfp2-s911` experiment. See [the MIT license](../../src/native/LICENSE.TesseraX).

From the repository root run `./script/setup.sh` for a fresh installation or `./script/setup.sh --portfolio` to rebuild both engines. Run `./script/run.sh b911 INPUT.json OUTPUT.json` for B911 alone. See the [order instructions](../../README.md#cutting-plans) for the two-engine race.
