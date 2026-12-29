#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}/.."
if [[ "${1:-}" == "--" ]]; then shift; fi
exec uv run --locked python -m scripts.export_schema "$@"
