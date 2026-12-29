#!/usr/bin/env bash
# Run every gate, then report their exit statuses. Optional arguments select gates.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}/.."

checks=(lint format types architecture contracts auth0)
if (( $# )); then checks=("$@"); fi
for check in "${checks[@]}"; do
  case "$check" in
    lint|format|types|architecture|contracts|auth0) ;;
    *) echo "Unknown check: ${check}. Choose: lint format types architecture contracts auth0." >&2; exit 2 ;;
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
    auth0) node --test tests/auth0-provision-user.test.cjs || status=$? ;;
    contracts)
      bash "${SCRIPT_DIR}/export-openapi.sh" --check || status=$?
      bash "${SCRIPT_DIR}/export-schema.sh" core --check || status=$?
      bash "${SCRIPT_DIR}/export-schema.sh" response --check || status=$?
      ;;
  esac
  echo "${check}: exit ${status}"
  if (( status != 0 )); then failed=1; fi
done
exit "$failed"
