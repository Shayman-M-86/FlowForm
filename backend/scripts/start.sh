#!/usr/bin/env bash
# Port and concurrency match FlowForm's existing backend deployment defaults.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}/.."
exec "${UV_PROJECT_ENVIRONMENT:-.venv}/bin/uvicorn" app.core.app:create_app --factory \
  --host "${HOST:-0.0.0.0}" --port "${PORT:-5000}" \
  --workers "${WEB_CONCURRENCY:-2}" --no-access-log "$@"
