#!/usr/bin/env bash
# Explicit PostgreSQL migrations. Example: migrate.sh core upgrade head --sql
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}/.."
case "${1:-}" in
  core|response) database="$1"; shift ;;
  *) echo "Usage: migrate.sh core|response <alembic command and options>" >&2; exit 2 ;;
esac
if (( $# == 0 )); then echo "Specify an Alembic command, for example: upgrade head" >&2; exit 2; fi
exec "${UV_PROJECT_ENVIRONMENT:-.venv}/bin/alembic" -c alembic.ini -n "$database" "$@"
