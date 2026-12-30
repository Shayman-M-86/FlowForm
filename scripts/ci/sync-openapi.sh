#!/usr/bin/env bash
# Generate API contracts or verify them without touching generated files.
set -euo pipefail
cd "$(dirname "$0")/../../frontend"

if (( $# > 1 )) || [[ $# == 1 && $1 != --check ]]; then
  echo "Usage: $0 [--check]" >&2
  exit 2
fi

uv run --locked --directory ../backend --group dev python -m scripts.export_openapi "$@"
pnpm exec redocly lint ../backend/openapi.yaml --config ../backend/.redocly.yaml
pnpm exec openapi-typescript ../backend/openapi.yaml -o apps/studio-app/src/api/generated/schema.ts \
  --root-types --root-types-no-schema-prefix "$@"
pnpm run generate:types "$@"
