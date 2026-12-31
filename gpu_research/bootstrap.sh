#!/usr/bin/env bash
# Local to this Linux work directory. No credentials or remote control involved.
set -euo pipefail
cd "$(dirname "$0")/.."
r="$PWD/.gpu"
mkdir -p "$r"/{bin,logs,results,gates,fatbins}
export PATH="$HOME/.cargo/bin:/usr/local/cuda/bin:$PATH"
command -v nvcc >/dev/null
cuda=$(dirname "$(dirname "$(readlink -f "$(command -v nvcc)")")")
[ -f "$cuda/include/cuda.h" ]
python3 - <<'PY' | tee "$r/logs/hardware.json"
import json,os,subprocess,pathlib
q=lambda fields: subprocess.check_output(['nvidia-smi','--query-gpu='+fields,'--format=csv,noheader,nounits'],text=True).strip().splitlines()
gpu=q('name,memory.total,compute_cap,driver_version')
assert len(gpu)==1, gpu
name,mb,cc,driver=map(str.strip,gpu[0].split(','))
assert 'A100' in name and int(mb)>78000 and cc=='8.0',gpu
cpu=len(os.sched_getaffinity(0))
quota=pathlib.Path('/sys/fs/cgroup/cpu.max')
if quota.exists():
    n,p=quota.read_text().split()
    if n!='max':cpu=min(cpu,int(n)//int(p))
assert cpu>=2, cpu
print(json.dumps(dict(gpu=name,vram_mib=int(mb),cc=cc,driver=driver,effective_cpus=cpu,
    affinity=sorted(os.sched_getaffinity(0)),max_jobs=min(64,cpu//2),
    mem_total=pathlib.Path('/proc/meminfo').read_text().splitlines()[0],
    nvcc=subprocess.check_output(['nvcc','--version'],text=True).strip())))
PY
uuid=$(nvidia-smi --query-gpu=uuid --format=csv,noheader | head -n1)
[[ "$uuid" =~ ^GPU-[[:xdigit:]-]{36}$ ]]
touch "$r/gates/0"
{
  printf 'export CUDA_HOME=%q IU_CUDA=1 IU_CUDA_GATES=%q CUDA_VISIBLE_DEVICES=%q IU_CUDA_UUID=%q CUDA_DEVICE_ORDER=PCI_BUS_ID\n' "$cuda" "$r/gates" "$uuid" "$uuid"
  echo 'export PATH="$HOME/.cargo/bin:$CUDA_HOME/bin:$PATH"'
  echo 'export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1'
  printf 'export RUSTUP_TOOLCHAIN=%q\n' "${IU_RUST:-1.99.1}"
} > "$r/env.sh"
source "$r/env.sh"
if ! command -v rustup >/dev/null; then
  curl -fsSL https://sh.rustup.rs -o "$r/rustup-init.sh"
  sh "$r/rustup-init.sh" -y --no-modify-path --profile minimal --default-toolchain "$RUSTUP_TOOLCHAIN"
elif ! rustup toolchain list | grep -Fq "$RUSTUP_TOOLCHAIN"; then
  rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal
fi
if ! python3 -c 'import checker,numpy,shapely,tqdm; assert int(shapely.__version__.split(".")[0]) >= 2' >/dev/null 2>&1; then
  python3 -m pip install -q numpy 'shapely>=2' tqdm
  python3 -c 'import checker,numpy,shapely,tqdm; assert int(shapely.__version__.split(".")[0]) >= 2'
fi
{ rustc -V; cargo -V; g++ --version | head -1; python3 --version; python3 -m pip list | grep -Ei '^(torch|triton|numpy|shapely|tqdm) '; for tool in nsys ncu; do command -v "$tool" || echo "$tool unavailable"; done; } | tee "$r/logs/tools.txt"
bash gpu_research/harness/build.sh "$r/bin/replay"
bash gpu_research/build_variant.sh baseline
bash gpu_research/build_variant.sh capture
bash gpu_research/compile.sh baseline
