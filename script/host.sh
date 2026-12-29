#!/usr/bin/env bash
# Install dependencies, build the solver, start the web app and open a public HTTPS tunnel.
# Optional: PASSWORD, PORT (8765), MAX_PARALLEL (4), MAX_THREADS (2).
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
tools=$PWD/perf/runs/tools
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

step "Install Python packages and build orders and fixed sheets"
IU_PYTHON_VERSION="${IU_PYTHON_VERSION:-3.14}" ./script/setup.sh

step "Start"
export PORT="${PORT:-8765}" MAX_PARALLEL="${MAX_PARALLEL:-4}" MAX_THREADS="${MAX_THREADS:-2}"
export NEST="$PWD/solver/target-train/release/nest"
# Leave IU_NEST_BIN unset unless supplied by the caller. The order worker
# can fall back if its default binary disappears, but explicit paths are strict.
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
