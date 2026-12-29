#!/usr/bin/env bash
set -euo pipefail

# Assemble the dev secret files for the development Compose stack into a tmpfs
# directory. Two sources, by ownership:
#
#   1. Shared/persistent values -> AWS Secrets Manager (fetched via your
#      `aws login` session). Only what genuinely must persist or cannot
#      be generated lives there:
#        flowform/nonprod/app-secrets: auth0_mgmt_secret,
#          and optional openai_api_key (AI import is disabled without it)
#      (dev and staging share the "nonprod" security scope — separate KMS keys
#      and one secret set for both; see infra/deployment/aws/cdk security_stack.py)
#   2. Machine-local throwaways -> generated on this machine
#      (scripts/secrets/generate-secrets.sh, invoked below when any file
#      is missing): the four local-Postgres passwords. They stay in
#      gitignored infra/env/dev/secrets/ so they survive reboots alongside
#      the Postgres volume they initialised (regenerating them requires a
#      DB volume reset), and are copied into the tmpfs dir here so
#      Compose bind-mounts that complete directory read-only at /run/secrets.
#
# This mirrors the EC2 bootstrap flow (see the Secrets and Configuration
# Bootstrap section in
# infra/deployment/aws/cdk/docs/implementation-sketch/caddy-ec2-implementation-notes.md);
# on EC2 the DB passwords come from the database stack/RDS instead.
#
# Usage:
#   scripts/secrets/fetch-dev-secrets.sh
#   FLOWFORM_SECRET_DIR="$XDG_RUNTIME_DIR/flowform-secrets" \
#     docker compose -f infra/containers/runtime/development/compose/compose.yml up -d
#
# (Export FLOWFORM_SECRET_DIR in your shell rc so compose always finds it.)
# tmpfs empties on reboot — just re-run this script.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
DOCKER_DIR="${PROJECT_ROOT}/infra/env/dev"
ENV_NAME=dev

# Refuse to fall back to /tmp: on many systems (WSL2 included) it is real
# disk, which silently defeats the never-on-disk goal for fetched values.
if [[ -z "${XDG_RUNTIME_DIR:-}" ]]; then
  echo "error: XDG_RUNTIME_DIR is not set; refusing to write secrets to disk." >&2
  echo "       (expected a tmpfs like /run/user/\$UID)" >&2
  exit 1
fi
if ! findmnt -n -o FSTYPE --target "${XDG_RUNTIME_DIR}" 2>/dev/null | grep -q tmpfs; then
  echo "error: ${XDG_RUNTIME_DIR} is not tmpfs; refusing to write secrets to disk." >&2
  exit 1
fi

OUT_DIR="${FLOWFORM_SECRET_DIR:-${XDG_RUNTIME_DIR}/flowform-secrets}"
# Restrict runtime copies to a child of the caller's tmpfs directory.
RUNTIME_DIR_REAL="$(realpath -e -- "${XDG_RUNTIME_DIR}")"
OUT_DIR_REAL="$(realpath -m -- "${OUT_DIR}")"
case "${OUT_DIR_REAL}" in
  "${RUNTIME_DIR_REAL}"/*) ;;
  *)
    echo "error: FLOWFORM_SECRET_DIR must be below ${RUNTIME_DIR_REAL}" >&2
    echo "       got: ${OUT_DIR_REAL}" >&2
    exit 1
    ;;
esac
if [[ "${OUT_DIR_REAL}" == "${RUNTIME_DIR_REAL}" ]]; then
  echo "error: refusing to use the runtime directory itself for secrets" >&2
  exit 1
fi
OUT_DIR="${OUT_DIR_REAL}"
if [[ -d "$OUT_DIR" && ! -O "$OUT_DIR" ]]; then
  echo "error: runtime directory is owned by another user. Set FLOWFORM_SECRET_DIR to your own tmpfs directory." >&2
  exit 1
fi
# Secrets Manager namespace — dev shares the nonprod security scope with
# staging; ENV_NAME still names the local files compose expects.
SCOPE_NAME=nonprod

command -v aws >/dev/null 2>&1 || { echo "error: aws CLI not found" >&2; exit 1; }

echo "==> Fetching flowform/${SCOPE_NAME}/app-secrets"
APP_JSON="$(aws --profile "${AWS_PROFILE:-flowform-dev}" secretsmanager get-secret-value \
  --secret-id "flowform/${SCOPE_NAME}/app-secrets" \
  --query SecretString --output text)"

DB_PASSWORD_NAMES=(DATABASE_CORE_APP_PASSWORD DATABASE_CORE_INIT_PASSWORD
  DATABASE_RESPONSE_APP_PASSWORD DATABASE_RESPONSE_INIT_PASSWORD)

for name in "${DB_PASSWORD_NAMES[@]}"; do
  if [[ ! -f "${DOCKER_DIR}/secrets/${name}.${ENV_NAME}.secret.txt" ]]; then
    echo "==> Missing local DB passwords; generating throwaways"
    bash "${SCRIPT_DIR}/generate-secrets.sh" "${ENV_NAME}" \
      --output-dir "${DOCKER_DIR}/secrets" >/dev/null
    break
  fi
done

# Keep the directory inode across restarts. Docker bind mounts continue to
# reference it when Compose reuses an existing container.
# 711, not 700: the Postgres containers run initdb as the non-root postgres
# user (uid 999), which must traverse this directory to reach the DB password
# files below. With 700 the traversal fails and every path under it resolves
# as ENOENT, which the init script reports as "secret file not found" even
# though the file exists and is mode 644. --x grants traversal only: other
# users still cannot list the directory, so the 600 files below stay private.
install -d -m 711 -- "${OUT_DIR}"
umask 077

write_key() { # $1=json blob  $2=json key  $3=file name
  python3 -c '
import json, sys
value = json.load(sys.stdin)[sys.argv[1]]
if not value:
    raise SystemExit(f"error: empty value for key {sys.argv[1]!r} — seed it first")
print(value, end="")
' "$2" > "${OUT_DIR}/$3" <<< "$1"
}

# A fresh local database needs its own permission and submission signing keys.
# Persist them across --keep-data restarts. Copy the signing material into tmpfs alongside the database passwords.
signing_dir="${DOCKER_DIR}/secrets/signing"
if [[ ! -d "$signing_dir" ]]; then
  (cd "$PROJECT_ROOT/backend" && uv run --locked python -m scripts.generate_signing_keys --directory "$signing_dir" --key-id local)
fi
for key in FLOWFORM_PERMISSION_SIGNING_SECRET FLOWFORM_SUBMISSION_SIGNING_PRIVATE_KEY FLOWFORM_SUBMISSION_VERIFICATION_KEYS FLOWFORM_SUBMISSION_SIGNING_KEY_ID; do
  install -m 600 "$signing_dir/$key" "$OUT_DIR/$key"
done
write_key "${APP_JSON}" auth0_mgmt_secret FLOWFORM_AUTH0_MGMT_SECRET

# Optional: an empty file leaves AI import disabled (the backend returns 503).
python3 -c '
import json, sys
print(json.load(sys.stdin).get("openai_api_key") or "", end="")
' > "${OUT_DIR}/FLOWFORM_OPENAI_API_KEY" <<< "${APP_JSON}"

# 644, not 600: the Postgres containers read these as the non-root
# postgres user during initdb. They're machine-local throwaways, and the
# 0711 runtime directory allows traversal only. Signing keys use mode 0600.
for name in "${DB_PASSWORD_NAMES[@]}"; do
  install -m 644 "${DOCKER_DIR}/secrets/${name}.${ENV_NAME}.secret.txt" \
    "${OUT_DIR}/${name}"
  install -m 644 "${OUT_DIR}/${name}" \
    "${OUT_DIR}/${name}.${ENV_NAME}.secret.txt"
done

# Verify every expected secret is a non-empty regular file before handing the
# directory to Compose. This prevents containers starting with a partial
# /run/secrets mount after an interrupted fetch.
expected=(
  FLOWFORM_PERMISSION_SIGNING_SECRET
  FLOWFORM_SUBMISSION_SIGNING_PRIVATE_KEY
  FLOWFORM_SUBMISSION_VERIFICATION_KEYS
  FLOWFORM_SUBMISSION_SIGNING_KEY_ID
  FLOWFORM_AUTH0_MGMT_SECRET
  "${DB_PASSWORD_NAMES[@]}"
)
for name in "${expected[@]}"; do
  f="${OUT_DIR}/${name}"
  if [[ ! -f "${f}" || ! -s "${f}" ]]; then
    echo "error: ${f} is missing or empty after write — aborting so compose" >&2
    echo "       is never started against an incomplete secret dir." >&2
    exit 1
  fi
done

echo "==> Wrote ${#expected[@]} runtime secrets to ${OUT_DIR}"
echo "==> Run compose with: FLOWFORM_SECRET_DIR=${OUT_DIR}"
