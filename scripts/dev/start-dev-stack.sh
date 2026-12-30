#!/usr/bin/env bash
set -Eeuo pipefail

# Fresh databases initialize roles, schemas and permissions on first startup.
# Resetting the volumes also recovers from a partially initialized database.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"

COMPOSE_FILE="${REPO_ROOT}/infra/containers/runtime/development/compose/compose.yml"
FETCH_SCRIPT="${REPO_ROOT}/scripts/secrets/fetch-dev-secrets.sh"

KEEP_DATA=0
ASSUME_YES=0

log()  { printf '\n[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
die()  { printf '\nerror: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage: scripts/dev/start-dev-stack.sh [--keep-data | --yes]

Build and start the development stack. By default, prompt before deleting
both local PostgreSQL volumes and all their data.
  --keep-data  Preserve existing volumes
  --yes, -y    Delete volumes without prompting
  --help, -h   Show this help
EOF
}

while (( $# )); do
  case "$1" in
    --keep-data) KEEP_DATA=1 ;;
    --yes|-y)    ASSUME_YES=1 ;;
    -h|--help)   usage; exit 0 ;;
    *)           die "unknown argument: $1 (try --help)" ;;
  esac
  shift
done

[[ -f "$COMPOSE_FILE"    ]] || die "missing compose file: $COMPOSE_FILE"
[[ -f "$FETCH_SCRIPT"    ]] || die "missing script: $FETCH_SCRIPT"

command -v docker >/dev/null 2>&1 || die "docker not found"
docker info >/dev/null 2>&1 || die "docker daemon is not reachable"

# fetch-dev-secrets.sh enforces this too, but failing here keeps us from
# prompting about destroying volumes before discovering we cannot proceed.
[[ -n "${XDG_RUNTIME_DIR:-}" ]] \
  || die "XDG_RUNTIME_DIR is not set; secrets must land on tmpfs, not disk."

export FLOWFORM_SECRET_DIR="${FLOWFORM_SECRET_DIR:-${XDG_RUNTIME_DIR}/flowform-secrets}"

# Confirm the destructive step up front, before any work is done.
if (( ! KEEP_DATA && ! ASSUME_YES )); then
  if [[ -t 0 ]]; then
    printf '\nThis deletes the dev Postgres volumes; all local dev data\n'
    printf 'and collected responses will be lost. Use --keep-data to skip.\n'
    read -r -p 'Continue? [y/N] ' reply
    [[ "$reply" =~ ^[Yy]$ ]] || die "aborted"
  else
    die "refusing to delete volumes without a TTY; pass --yes or --keep-data"
  fi
fi

# Validate configuration before preparing dev secrets.
export AWS_PROFILE="${AWS_PROFILE:-flowform-dev}"
docker compose -f "$COMPOSE_FILE" config --format json | python3 -c '
import json, sys
env = json.load(sys.stdin)["services"]["backend"]["environment"]
keys = [env.get(key) for key in ("FLOWFORM_ENCRYPTION_KMS_KEY_ARN", "FLOWFORM_ENCRYPTION_LINKAGE_KMS_KEY_ARN")]
if not all(keys) or keys[0] == keys[1] or any("replace-" in value for value in keys):
    raise SystemExit("Provide distinct survey and linkage KMS key ARNs in dev configuration.")
if not env.get("FLOWFORM_AUTH0_MGMT_ID"):
    raise SystemExit("Provide FLOWFORM_AUTH0_MGMT_ID in infra/env/dev/.backend.env.")
'

log "Fetching dev secrets from AWS Secrets Manager..."
bash "$FETCH_SCRIPT"

if (( KEEP_DATA )); then
  log "Keeping existing local API volumes..."
else
  log "Stopping stack and deleting Postgres volumes..."
  docker compose -f "$COMPOSE_FILE" down -v
fi

log "Building and starting the stack..."
docker compose -f "$COMPOSE_FILE" up -d --build --wait --wait-timeout 150

log "Stack is up. FLOWFORM_SECRET_DIR=${FLOWFORM_SECRET_DIR}"
printf '  docker compose -f %s logs -f backend\n\n' "$COMPOSE_FILE"
