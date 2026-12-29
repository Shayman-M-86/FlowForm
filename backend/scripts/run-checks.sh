#!/usr/bin/env bash
# Run every gate, then report their exit statuses. Optional arguments select gates.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}/.."

checks=(lint format types architecture contracts)
if (( $# )); then checks=("$@"); fi
for check in "${checks[@]}"; do
  case "$check" in
    lint|format|types|architecture|contracts) ;;
    *) echo "Unknown check: ${check}. Choose: lint format types architecture contracts." >&2; exit 2 ;;
  esac
done

failed=0
for check in "${checks[@]}"; do
  status=0
  case "$check" in
    lint) uv run --locked ruff check app tests scripts || status=$? ;;
    format) uv run --locked ruff format --check app tests scripts || status=$? ;;
    types) uv run --locked pyrefly check app tests scripts || status=$? ;;
    architecture) uv run --locked flowcheck diff || status=$? ;;
    contracts)
      uv run --locked python -m scripts.export_openapi --check || status=$?
      uv run --locked python -m scripts.export_schema core --check || status=$?
      uv run --locked python -m scripts.export_schema response --check || status=$?
      ;;
  esac
  echo "${check}: exit ${status}"
  if (( status != 0 )); then failed=1; fi
done
exit "$failed"
