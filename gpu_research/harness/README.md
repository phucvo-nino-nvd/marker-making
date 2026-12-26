# Offline CUDA replay for SM80

Use a reserved SM80 device on Linux x86-64, with exactly one device visible. The standalone replay does not acquire the solver's scheduler lease. Restrict it to a dedicated research allocation and trusted captures. No source, inputs or results are uploaded by these scripts.

## Capture

Run from the repository root. Copy the solver into temporary storage, excluding any Cargo target directory. The launcher generator refuses the tracked solver source. Build the disposable copy normally with CUDA enabled.

```bash
work=$(mktemp -d)
mkdir "$work/solver" "$work/inputs"
tar --exclude=target -C solver -cf - . | tar -C "$work/solver" -xf -
python3 gpu_research/harness/instrument.py "$work/solver"
export CUDA_HOME=${CUDA_HOME:-/usr/local/cuda}
IU_CUDA=1 cargo build --manifest-path "$work/solver/Cargo.toml" --release --offline --locked
```

Set `IU_CAPTURE_DIR=$work/inputs` and `IU_CAPTURE_LIMIT=2` in the environment of a **capture-only** solver invocation. Keep its normal GPU selection and lease settings. Use a new directory per solve to avoid PID reuse collisions. Inputs are written after host validation, before device initialization. Each type has a separate limit per process. The files contain the eight-byte type/version tag and input structs/arrays from the current solver ABI. Any capture I/O consumes solver time. A capture alone does not establish that the corresponding GPU launch completed.

## Replay

Point `bins` at the directory of the exact `compress.fatbin` and `slots.fatbin` to benchmark, e.g. Cargo's package-specific build output directory. Record the fixture and fatbin SHA-256 hashes externally alongside the GPU model, clock configuration and versions. Leave the directory of fixtures unchanged between runs.

```bash
h=gpu_research/harness
bash "$h/build.sh" "$work/replay"
python3 "$h/smoke.py" "$work/smoke"
"$work/replay" --input "$work/smoke" --inspect
"$work/replay" --input "$work/smoke" --fatbins "$bins" --out "$work/smoke-results" --repeat 1
"$work/replay" --input "$work/inputs" --fatbins "$bins" --out "$work/base" \
    --warmup 1 --repeat 5 > "$work/base.jsonl"
```

One `.iug` path can replace the input directory. The optional `--inspect` only parses the files and reports maximum launch counts without initializing CUDA. It still requires the driver library to link. Use synthetic data for launch checks only. Repeat with the same inputs, warmups, repetitions and step configuration, swapping only the fatbin directory and output paths for each variant. Use identical kernel symbols, block sizes and parameter ABI. The generated replay inherits the base solver's launch geometry. A different launch geometry would require an explicitly matched launcher.

Compression executes the entire recorded `Params.steps` schedule, ignoring convergence and time budget. An explicit `--steps N` overrides the schedule length, including its role in the solver's numerical formulas. Slots consume all objects in the original groups of 12. Each repetition re-allocates the workspace and resets device inputs. The CUDA context and loaded module are reused, outside the measured launcher. Kernel event pairs are preallocated, with no added synchronization between launches. Original synchronization and readbacks stay in place.

Each measured run saves all slot results or all best poses and scores in a `.bin` file. JSONL on stdout reports `kernel_ms` per kernel, `launches`, `kernel_sum_ms`, `total_ms` from the first start to last end event including stream gaps, and `wall_ms` around the instrumented host launcher including validation, allocation, transfers and cleanup. Tiny kernel timings can include event or submission overhead. Compare like-for-like and validate end-to-end performance separately. Missing launches, invalid results or CUDA failures invalidate a run.

For lower-overhead A/B timing, add `--plain` to **both** replay commands. This allocates a single pair of CUDA events and records them around the first and last launches of each repetition. The same launch counts and saved results are checked. In this mode JSONL includes `"plain":true`, `total_ms`, `wall_ms` and `launches`, with `kernel_ms` empty and `kernel_sum_ms` set to `null`. Use the default mode for per-kernel measurements. Keep the two modes separate when comparing timings.

## Compare

```bash
python3 "$h/compare.py" "$work/base" "$work/base" --reference-repeat 0
python3 "$h/compare.py" "$work/base" "$work/candidate"
```

Outputs include a fixture fingerprint (FNV-1a 64-bit) and effective parameters. Compare checks those plus the file set, then each slot placement byte for byte. Compression requires matching kind IDs, finite values and an absolute difference at most `atol + rtol * abs(baseline)` for x, y, angle, energy and worst. Both tolerances default to 1e-5 and can be set explicitly. The script emits JSONL, exits 0 on a match, 1 on differences and nonzero on invalid or missing data. Atomic floating-point accumulation can vary across repeated baseline runs. Report self-drift, per-field deltas and the original independent layout checker results before drawing quality conclusions.
