"""Opt-in builds and paired runs for the old nest solver."""

if __name__ == "perf":
    # Keep "cd old && python -m perf.speedup" working with the shared root modules.
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
