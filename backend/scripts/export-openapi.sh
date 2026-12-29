#!/usr/bin/env bash
# Same interface as FlowForm/backend/scripts/export-openapi.sh; works from any cwd.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}/.."

# pnpm forwards this separator in `pnpm run openapi:export -- --check`.
if [[ "${1:-}" == "--" ]]; then shift; fi
exec uv run --locked --group dev python -m scripts.export_openapi "$@"
