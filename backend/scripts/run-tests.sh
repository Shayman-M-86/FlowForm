#!/usr/bin/env bash
# Native pytest entry point retaining FlowForm's compact-output option.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}/.."

if [[ ${1:-} == --ai ]]; then
  shift
  set -- -q --tb=short --show-capture=no "$@"
fi
exec uv run --locked --group dev pytest "$@"
