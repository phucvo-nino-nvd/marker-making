# Local patches to sparrow 0.3.0 (rev 6186a79e)

The shared strip executable enables the existing vacancy sampler for B911
with `enable_vacancies()`. This keeps the full strip width and leaves ordinary
non-periodic searches unchanged. Each worker still owns its own vacancy list.

1. `src/optimizer/separator.rs`, `Separator::separate`: check `term.kill()` at the start of every iteration of the
   inner loop. Upstream checks it only between strikes, so one call could run for tens of seconds past its deadline on
   large or tight instances.
2. `SeparatorConfig::max_threads` caps the native Rayon pool independently of `n_workers`. Each
   iteration still evaluates every worker's move and keeps the one with the lowest weighted overlap.
   The upstream preset allows one thread per worker.
3. Optional sibling pose fusion in `src/optimizer/fusion.rs`. Keep each physical
   copy's tracker row across worker layouts, collect mixed-pose collisions with
   the spatial index, and minimize the fixed GLS energy per interaction component.
   A bounded enumeration, binary feasibility pass and coordinate descent refine
   the component-wise choice. Rebuild losses with the same weights, keeping
   collisions found in either query direction. Require a gain above one part
   per million over all siblings in both the original score and an f64 sum.
   A zero must pass the full layout geometry check. An expired terminator
   abandons optional fusion and keeps the best sibling with its tracker.
   Catalog storage is limited to 32 MiB. A pose-box preflight returns the winning sibling
   before allocating oversized pair tables. Normal logs report catalog high water and each
   memory skip. Probe mode also emits a T6PROBE_MEMORY counter on a skip.
   The default path retains best-worker selection and its RNG stream.
   `--fuse-workers` enables fusion. `--probe-fusion` measures it on the
   best-worker trajectory and writes per-iteration diagnostics to stderr.
4. Expose the existing coordinate descent in the sample module so the raster append can refine an externally selected pose.

5. `Separator::fuse_pool_parents` in `src/optimizer/fusion.rs` restores two
   same-width restart snapshots into existing workers, verifies matching copy
   types by slot order and builds fresh unit-weight trackers. It reuses the
   sibling catalogue and full geometric acceptance test on those two workers.
   The opt-in engine flags are `--pool-fuse` and `--probe-pool-fuse`. The probe
   follows the original restart selection after recording the comparison.
   Pool parent initialization uses the directional-contact union, the scored move
   checks both floating-point accumulations, and catalogue construction and
   verification observe the current growth-attempt deadline.
6. Expose `optimizer::explore::practically_contained_items` so the nesting engine
   and Sparrow use the same containment test when swapping pieces.
7. Periodic bands use the selected inventory in the strip lower bound.
   The separation evaluator and collision tracker include both adjacent
   images and charge the top and bottom walls once. Debug builds verify
   these periodic losses in both directions. Uniform sampling covers
   one period. Recent vacated boxes supply additional relocation proposals,
   evaluated under the same collision rules. Ordinary strips and fixed sheets
   keep their original bound and sampling path.
8. `SeparationEvaluator` selects Jagua's 4C vertex transform when
   `IU_C_RUST=1`. The default uses the existing two-pass transform. The
   [differential tests](../../tests/avx_equivalence.rs) select both paths
   in the same process using `with_vertex_avx`.
9. `IU_C_ROT_CACHE=1` enables an evaluator-local cache of two orientations
   for discrete and fixed rotations. The default is off. Continuous rotation
   and additional orientations use the existing transform selected by
   `IU_C_RUST`. The [worker test](../../tests/worker_equivalence.rs) compares
   all four flag combinations with the same seeded search and move budget.
10. Fixed-grain placement can need over 1,000 evaluations (`set_000005.json`).
    Coordinate descent keeps the best pose instead of failing an assertion.
    Each refinement stops at the usual step thresholds or after 4,096
    two-candidate rounds, whichever comes first.
