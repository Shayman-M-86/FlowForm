#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root/backend"
uv run --locked python "$root/scripts/dev/hybrid-local/sample.py" response "$@"
