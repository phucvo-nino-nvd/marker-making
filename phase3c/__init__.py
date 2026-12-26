"""CPU-only follow-up to 3B. The baseline always uses the full 3B path."""

MODES = ("base3b", "overlap", "schedule", "both3c")


def flags(mode):
    if mode not in MODES:
        raise ValueError(mode)
    return dict(profile_pair=True, profile_check=True, profile_duet=True,
                profile_overlap=mode in ("overlap", "both3c"),
                profile_schedule=mode in ("schedule", "both3c"))
