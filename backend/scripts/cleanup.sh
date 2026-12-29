#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}/.."
exec "${UV_PROJECT_ENVIRONMENT:-.venv}/bin/python" -m app.core.submission_cleanup "$@"
