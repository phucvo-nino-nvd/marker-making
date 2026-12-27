# B911 + NFP2

The 16-core solver is the archived `nfp2-16-s911-300` version of B911. Its Python planner runs six constructors, seven compressors, two NFP workers and one coordinator. CPU selection uses Linux topology rather than a machine-specific CPU number offset. The Rust strip helper and native kernels are built separately from the main solver to preserve their original dependencies and interfaces.

The source of the small-marker helper in `solver/finals/nest.cpp` comes from the TesseraX-based `compare300-nfp2-s911` experiment, including its incremental NFP tables. See [the upstream MIT license](solver/finals/LICENSE.TesseraX). The Python coordinator, strip solver and geometry helpers are based on B911 commit `43cc0b3`.

From the repository root run `./script/portfolio.sh` and follow [the order instructions](../solver/README.md#cutting-plans). The parent process checks both engines' results with the same checker.
