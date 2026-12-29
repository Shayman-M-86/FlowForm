#!/usr/bin/env bash
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
: "${FLOWFORM_DEV_ACCESS_TOKEN:?Set FLOWFORM_DEV_ACCESS_TOKEN to your Studio development API access token}"
"$root/scripts/dev/start-dev-stack.sh" "$@"
cd "$root/backend"
uv run --locked python "$root/scripts/dev/hybrid-local/sample.py" both
unset FLOWFORM_DEV_ACCESS_TOKEN
cd "$root/frontend"
exec pnpm run dev:studio
