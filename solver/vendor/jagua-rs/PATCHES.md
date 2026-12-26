# Local changes to jagua-rs 2.0.0

This directory vendors the MPL-2.0 crate from crates.io, SHA-256 `bd9a7090b532d11d6e6a7ef3ad50646848b3a59025dc7970f2a77c38dcd743fd`, upstream commit `783a1f27171c3ee64c0ac7282d961ff210bb97ee`. The solver selects it with a Cargo path patch.

The `speed2` feature enables two changes. In `collision_detection/hazard_index.rs`, four SSE comparisons produce the original ordered rectangle mask. In `collision_detection/cd_engine.rs`, a snapshot carries keys for validating a fast lookup in the current removal list. Both have portable fallbacks. The mathematical argument appears in section 9 of the solver's METHOD.md.

For periodic cutting bands, the single-request strip process enables horizontal
wrapping before creating an instance. In `src/probs/spp/entities`, the strip
retains its physical height and represents one period in its width. The
collision container extends four periods in either direction. Each placement
wraps its bounding-box centre into the central period. The default boundary
condition remains unchanged for open strips and fixed sheets.
