#!/usr/bin/env bash
# Resolve project paths from the repository root.
set -euo pipefail
CDPATH= cd -- "$(dirname "$0")/.."
export PATH="$HOME/.cargo/bin:$PATH"

usage() {
    cat <<'HELP'
Usage: ./script/run.sh COMMAND [arguments...]
  order INPUT OUTPUT    Plan a cutting order
  b911 INPUT OUTPUT     Run B911 alone
  sheet INPUT OUTPUT    Nest pieces on a fixed sheet
  check INPUT RESULT    Validate a cutting plan
  bench                 Benchmark orders or fixed sheets
  perf                  Run a performance profile
  test                  Run Python tests
  test-rust             Run tests for the main Rust crate
Pass --help after a command to see its options.
HELP
}

case "${1:-}" in
    order) module=solver.cutting.cli ;;
    b911)  module=solver.cutting.b911.cli ;;
    sheet) module=solver.solve ;;
    check) module=checker ;;
    bench) module=bench ;;
    perf)  module=perf.speedup ;;
    test)  module=unittest ;;
    test-rust) shift; exec cargo test --locked --release --manifest-path solver/Cargo.toml "$@" ;;
    ""|-h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
esac
shift
[[ -x .venv/bin/python ]] || { echo "Run ./script/setup.sh first." >&2; exit 1; }
export PYTHONDONTWRITEBYTECODE=1
if [[ "$module" == unittest && $# == 0 ]]; then
    set -- discover -s test
fi
exec .venv/bin/python -u -m "$module" "$@"
