#!/usr/bin/env bash
# Install dependencies, build the solver, start the web app and open a public HTTPS tunnel.
#
#   ./script/host.sh              CPU, or the only GPU if the machine has exactly one
#   GPU_ID=0 ./script/host.sh     use this GPU (required when there are several)
#   GPU_ID=none ./script/host.sh  CPU only
#
# Optional: PASSWORD, PORT (8765), MAX_PARALLEL (4), MAX_THREADS (2), CUDA_HOME, IU_CUDA_GATES.
# Set TUNNEL_TOKEN to use a named Cloudflare tunnel with a fixed address (route it to
# http://127.0.0.1:$PORT). Otherwise the address changes on every run.
set -euo pipefail
CDPATH= cd -- "$(dirname "$0")/.."
die() { echo "host.sh: $*" >&2; exit 1; }
step() { printf '\n==> %s\n' "$*"; }

[ "$(uname -s):$(uname -m)" = Linux:x86_64 ] || die "Linux x86-64 is required"
for tool in curl cc c++ ar; do
  command -v "$tool" >/dev/null || die "missing '$tool' (on Ubuntu: sudo apt install build-essential curl)"
done
tools=$PWD/runs/tools
mkdir -p "$tools"
export PATH="$tools:$HOME/.cargo/bin:$HOME/.local/bin:$PATH"

step "Tools"
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
command -v cargo >/dev/null ||
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --no-modify-path
if ! command -v cloudflared >/dev/null; then
  curl -fL --progress-bar -o "$tools/cloudflared.part" \
    https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64
  chmod +x "$tools/cloudflared.part"
  mv "$tools/cloudflared.part" "$tools/cloudflared"
fi

step "Python packages"
[ -x .venv/bin/python ] || uv venv --python 3.14 .venv
uv pip install --quiet --python .venv/bin/python -r requirements.txt

step "GPU"
unset IU_CUDA IU_CUDA_UUID
gpu=${GPU_ID:-}
if [ -z "$gpu" ]; then
  list=$(nvidia-smi --query-gpu=index,name,memory.free,utilization.gpu --format=csv,noheader 2>/dev/null || true)
  case $(printf '%s' "$list" | grep -c '' || true) in
    0) gpu=none ;;
    1) gpu=${list%%,*} ;;
    *) echo "$list"; die "several GPUs found: choose one with GPU_ID=<index>, or GPU_ID=none" ;;
  esac
fi
if [ "$gpu" = none ]; then
  echo "CPU only"
  export CUDA_VISIBLE_DEVICES=""
else
  info=$(nvidia-smi -i "$gpu" --query-gpu=uuid,compute_cap,name --format=csv,noheader) || die "cannot read GPU $gpu"
  IFS=, read -r uuid cap name <<<"$info"
  case ${cap// /} in 8.*) ;; *) die "the kernels target sm_80, but$name is compute capability$cap: use GPU_ID=none" ;; esac
  if [ -z "${CUDA_HOME:-}" ]; then
    nvcc=$(command -v nvcc || ls -d /usr/local/cuda/bin/nvcc /usr/local/cuda-*/bin/nvcc 2>/dev/null | tail -1 || true)
    [ -n "$nvcc" ] || die "nvcc not found: set CUDA_HOME, or use GPU_ID=none"
    CUDA_HOME=$(dirname "$(dirname "$(readlink -f "$nvcc")")")
  fi
  export CUDA_HOME IU_CUDA=1 CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$uuid" IU_CUDA_UUID="$uuid"
  export IU_CUDA_GATES="${IU_CUDA_GATES:-$PWD/runs/gpu-gates}"
  mkdir -p "$IU_CUDA_GATES"
  touch "$IU_CUDA_GATES/0"
  echo "GPU $gpu:$name, CUDA in $CUDA_HOME"
fi

step "Build cutting plan and nesting solvers"
./script/native/build.sh
cargo build --locked --release --manifest-path solver/Cargo.toml --target-dir solver/target
if [ "$gpu" != none ]; then
  # The solver silently falls back to the CPU, so check the device here.
  if ! cargo test --locked --release --manifest-path solver/Cargo.toml --target-dir solver/target \
    -- --ignored --test-threads=1 device_; then
    echo "WARNING: GPU checks failed. Only CPU will be offered." >&2
    unset IU_CUDA_UUID
    export CUDA_VISIBLE_DEVICES=""
  fi
fi

step "Start"
export PORT="${PORT:-8765}" MAX_PARALLEL="${MAX_PARALLEL:-4}" MAX_THREADS="${MAX_THREADS:-2}"
export NEST="$PWD/solver/target/release/nest"
export PASSWORD="${PASSWORD:-$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(12))')}"
pids=()
cleanup() {
  trap - EXIT INT TERM
  [ ${#pids[@]} -eq 0 ] || kill "${pids[@]}" 2>/dev/null || true
  wait || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

.venv/bin/python frontend/server.py &
pids+=($!)
for _ in $(seq 50); do
  kill -0 "${pids[0]}" 2>/dev/null || die "the web server stopped (is port $PORT in use?)"
  curl -s -o /dev/null "http://127.0.0.1:$PORT/" && break
  sleep 0.2
done
printf '\n  User:     any name\n  Password: %s\n  Address:  printed by cloudflared below. Press Ctrl+C to stop everything.\n\n' "$PASSWORD"

if [ -n "${TUNNEL_TOKEN:-}" ]; then
  cloudflared tunnel --no-autoupdate run &
else
  cloudflared tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" &
fi
pids+=($!)
wait -n || true
die "the web server or the tunnel stopped"
