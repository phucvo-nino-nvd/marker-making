"""Fail before starting the clock if Cargo produced a binary for the other task."""
import subprocess


def require_gap(binary, expected):
    try:
        value = subprocess.check_output([binary, "--print-gap-mm"], text=True, timeout=10).strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError(f"Cannot read gap from {binary}. Rebuild nest for this branch.") from error
    if value != str(expected):
        raise ValueError(f"Expected gap {expected} mm but {binary} reports {value!r}. Rebuild nest.")
