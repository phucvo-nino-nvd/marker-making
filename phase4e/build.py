"""Allowlisted CPU pairs for 4E. Never change the 4C defaults or their ABI."""
from unittest.mock import patch

from phase4c import build

CPU = ["-DIU_C_CPU"]
AVX = ["-mavx2", "-ffp-contract=off", "-DIU_E_LOAD_AVX2"]
MODES = {
    "avx": CPU + AVX,
    "ring": CPU + ["-DIU_E_RING"],
    "stress": CPU + ["-DIU_E_STRESS"],
    "fused": CPU + AVX + ["-DIU_E_RING", "-DIU_E_STRESS"],
    "fast": CPU + AVX + ["-DIU_E_STRESS"],
}


if __name__ == "__main__":
    with patch.dict(build.MODES, MODES):
        build.main()
