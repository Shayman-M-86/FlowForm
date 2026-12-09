#!/usr/bin/env bash
# Native pytest entry point retaining FlowForm's compact-output option.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}/.."

pytest_args=()
for arg in "$@"; do
  case "$arg" in
    --ai) pytest_args+=(-q --tb=short --show-capture=no) ;;
    --verbose) pytest_args+=(-vv) ;;
    --clean-rebuild|--live-external|--logs=*|--log-tail=*)
      echo "${arg} belongs to the old Docker runner; manage services separately and pass pytest options here." >&2
      exit 2 ;;
    *) pytest_args+=("$arg") ;;
  esac
done

exec uv run --locked --group dev pytest "${pytest_args[@]}"
