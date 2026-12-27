# IU autoresearch

Start from our teammate's IU v27 solver. Apply these priorities in order to
the screen, combined validation runs and any full comparison.

## Priority 0 — Validity and time limit

- **Every case must finish within 120 seconds**, including reading input and
  writing the final JSON. Keep the solver budgets below and the watchdog.
  The research session duration never extends a case's deadline.
- Solve offline from the input alone. Never recognize tests by name, hash or
  dimensions to return precomputed layouts. No network access during solving.
- Output complete sets with exact quantities. Preserve vertex order and circle
  radii. Allow only rotation and translation. Stay inside the sheet (edge
  contact allowed) and keep at least 1 mm between all pieces, including within
  a set. Use the independent checker via `bench.py` with its 1e-6 mm tolerance.
- Require a zero benchmark exit code and one valid SUCCESS row per expected
  input and seed. Reject any timeout, crash, invalid or missing result, even
  with a valid checkpoint or an average above 90%. Keep failed rows in totals
  at full-sheet waste (9,000,000 mm²). Never average only the successful subset.

## Priority 1 — Minimize total WA

Sum the unrounded WA column in `results.csv`. For N scheduled cases, mean
utilization is `1 - sum(WA) / (N * 9000000)`. Our internal target is **≥90%**.
Report utilization, gap in percentage points, maximum seconds per case and
failure count for the baseline and each validated candidate.

The validation milestone requires all 60 results (30 cases × 2 seeds) with
combined WA ≤ 54,000,000 mm². Only claim the full target after all 1,000
cases succeed with total WA ≤ 900,000,000 mm². Keep minimizing WA throughout
the requested budget, even after reaching 90% on validation.

## Priority 2 — Break WA ties by runtime

Compare matched runs using decimal CSV values. If the absolute difference in
total WA is **at least 0.01 mm²**, lower WA wins. For a smaller difference,
lower summed per-case `seconds` wins. Keep the incumbent if times also tie.
This sum is a local proxy pending the organizer's timing method. Use the same
rule on the 60 combined validation rows. A faster run cannot override priority 0.

## Before editing

Work only in the extracted package after `bash setup.sh`. Check `git status -sb`,
`git rev-parse iu-start`, the CPU allocation and `runs/results.tsv`. Start on
`autoresearch/iu` with a clean tree. If interrupted, inspect the trial branch
and logs before resuming. Preserve unrelated work.

Read `solver/README.md`, `solve.py`, `bench.py`, `checker.py`, and relevant Rust
sources. Change only `solver/src/`. Keep the CLI, time limits, watchdog, thread
budget, seeds, geometry rules, data, dependencies and evaluation fixed.

## Measurements

Run sequentially on the same Linux node and CPU allocation. Each case uses two
CPU threads. Use the following commands from the package root.

```sh
# Screen
.venv/bin/python bench.py 10 2 --time-limit 15 --seed 223
# Validate
.venv/bin/python bench.py 30 2 --time-limit 60 --seed 223
.venv/bin/python bench.py 30 2 --time-limit 60 --seed 224
# Full comparison only when explicitly requested
.venv/bin/python bench.py 1000 2 --time-limit 110 --seed 223
```

Record the unchanged solver's screen and both validation baselines on the
server before the first edit. Reuse matching results for the incumbent only
on the same node and allocation. Never compare different stages or seed sets.
Capture each command's output in a unique log in `runs/`. Check the printed
run directory's `results.csv` against priority 0. Stop if the baseline fails.

## One trial

1. Read past results and per-case differences. Choose one hypothesis about
   placement, search, compression or runtime. Create a fresh branch with
   `git switch -c trial/<id>` from the current best `autoresearch/iu`.
2. Edit and inspect the diff. Commit only your changes under `solver/src/`.
   Screen the candidate. Advance only if it wins under priorities 0–2.
3. Validate both seeds. Keep only if the candidate wins the combined comparison
   under priorities 0–2 and the following checks pass.

   ```sh
   cargo test --locked --release --manifest-path solver/Cargo.toml
   PYTHONPATH=. .venv/bin/python test/test_checker.py
   PYTHONPATH=. .venv/bin/python test/test_v27.py
   ```

4. Append one tab-separated row per measurement to `runs/results.tsv` using
   the existing header. Record the measured commit, stage, seed, total WA
   (NA on failure), final decision (baseline, keep, discard or error),
   output directory or error log, and a short hypothesis. Preserve all rows.
5. Switch back with `git switch autoresearch/iu`. For a keep only, run
   `git merge --ff-only trial/<id>`. Leave rejected trials on their own branches.
   Never reset, clean, push, or change the original IU repository.

Repeat for the requested number of trials or time budget. If unspecified, run
one trial. Finish on `autoresearch/iu` and report baseline, best commit, paired
WA change, failures and what remains unverified. Do not claim full-dataset
improvement without measuring both versions on all 1,000 cases.
