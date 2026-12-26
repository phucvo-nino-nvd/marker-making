# Local changes to jagua-rs 2.0.0

This directory vendors the MPL-2.0 crate from crates.io, SHA-256 `bd9a7090b532d11d6e6a7ef3ad50646848b3a59025dc7970f2a77c38dcd743fd`, upstream commit `783a1f27171c3ee64c0ac7282d961ff210bb97ee`. The solver selects it with a Cargo path patch.

The `speed2` feature enables two changes. In `collision_detection/hazard_index.rs`, four SSE comparisons produce the original ordered rectangle mask. In `collision_detection/cd_engine.rs`, a snapshot carries keys for validating a fast lookup in the current removal list. Both have portable fallbacks. The mathematical argument appears in section 9 of the solver's METHOD.md.

4C adds `SPolygon::transform_from_avx` in `geometry/primitives`. The optional
path fuses vertex transformation and bbox reduction. `Point` uses `repr(C)`
for consecutive x and y floats. Reflection and unsupported CPUs retain the
stock calculation. See [4C tests and measurement](../../../phase4c/rust/README.md).
