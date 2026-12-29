#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
export FLOWFORM_SECRET_DIR="${FLOWFORM_SECRET_DIR:-${XDG_RUNTIME_DIR:?}/flowform-secrets}"
docker compose -f "$root/infra/containers/runtime/development/compose/compose.yml" down
