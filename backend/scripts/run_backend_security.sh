#!/usr/bin/env bash
# Preserve FlowForm's security entry point using this project's locked groups.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}/.."
requirements="$(mktemp "${TMPDIR:-/tmp}/flowform-audit.XXXXXX")"
trap 'rm -f "$requirements"' EXIT

# Local workspace projects and the bundled native wheel are not public-index
# packages. Audit their third-party dependencies, without trying to install
# these local projects in pip-audit's isolated environment.
uv export --locked --all-groups --no-emit-workspace --no-emit-package flowcheck --no-emit-package flowform-cache \
  --no-hashes --output-file "$requirements" > /dev/null

failed=0
uv run --locked --group security pip-audit --no-deps --disable-pip --requirement "$requirements" || failed=1
uv run --locked --group security bandit -r app scripts -lll -iii || failed=1
uv run --locked --group security bandit -r tests -lll -iii -s B101,B110 || failed=1
exit "$failed"
