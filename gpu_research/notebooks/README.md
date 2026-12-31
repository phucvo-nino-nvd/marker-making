# Colab fallback

[Resonance_A100_Research.ipynb](Resonance_A100_Research.ipynb) is a manual fallback
for the same repository-root tarball used on Thunder Compute. Upload the notebook
to Colab, check your existing CU allowance, then request an A100 80 GB only when
ready. The notebook has no accelerator configured. It needs at least two effective
CPUs. No Drive mount or API key is used.

Provide the SHA-256 of a trusted local source tarball, with paths rooted at
`solver/`, `gpu_research/` and `data/`. Do not include a parent directory,
symlinks, caches, credentials or prior outputs. Limits are 256 MiB uploaded,
512 MiB unpacked, and 20,000 entries. Bootstrap can download build dependencies.
The hash check does not establish the trustworthiness of the code.

Run individual cells. Solo runs two training cases. Capture, replay and Triton
are optional. The four-hour limit and CU estimate apply to notebook commands
using the entered numbers. Monitor actual consumption in Colab. Export the ZIP,
verify it locally, and disconnect and delete the runtime to stop billing.
No CU purchases or cloud instance creation are automated.
