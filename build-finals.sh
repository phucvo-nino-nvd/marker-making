#!/usr/bin/env bash
set -euo pipefail
exec "$(dirname "$0")/solver/finals/build.sh" "$@"
