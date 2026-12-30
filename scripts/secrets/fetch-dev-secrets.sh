#!/usr/bin/env bash
set -euo pipefail

# Fetch shared Auth0 and optional OpenAI credentials into tmpfs.
# Local PostgreSQL passwords and signing keys persist in infra/env/dev/secrets/
# so existing database volumes remain usable across restarts.

# Usage:
#   scripts/secrets/fetch-dev-secrets.sh
#   FLOWFORM_SECRET_DIR="$XDG_RUNTIME_DIR/flowform-secrets" \
#     docker compose -f infra/containers/runtime/development/compose/compose.yml up -d
#
# (Export FLOWFORM_SECRET_DIR in your shell rc so compose always finds it.)
# tmpfs empties on reboot — just re-run this script.

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
DEV_DIR="${PROJECT_ROOT}/infra/env/dev"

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
OUT_DIR="${OUT_DIR_REAL}"
if [[ -d "$OUT_DIR" && ! -O "$OUT_DIR" ]]; then
  echo "error: runtime directory is owned by another user. Set FLOWFORM_SECRET_DIR to your own tmpfs directory." >&2
  exit 1
fi
command -v aws >/dev/null 2>&1 || { echo "error: aws CLI not found" >&2; exit 1; }

echo "==> Fetching flowform/nonprod/app-secrets"
APP_JSON="$(aws --profile "${AWS_PROFILE:-flowform-dev}" secretsmanager get-secret-value \
  --secret-id "flowform/nonprod/app-secrets" \
  --query SecretString --output text)"

DB_PASSWORD_NAMES=(DATABASE_CORE_APP_PASSWORD DATABASE_CORE_INIT_PASSWORD
  DATABASE_RESPONSE_APP_PASSWORD DATABASE_RESPONSE_INIT_PASSWORD)

# Keep existing passwords for initialized volumes. Never overwrite an existing file.
install -d -m 700 "${DEV_DIR}/secrets"
for name in "${DB_PASSWORD_NAMES[@]}"; do
  file="${DEV_DIR}/secrets/${name}.dev.secret.txt"
  if [[ ! -e "$file" ]]; then
    (umask 077; set -C; openssl rand -hex 32 >"$file")
  fi
  [[ -s "$file" ]] || { echo "Empty local password file: $file" >&2; exit 1; }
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

# Validate the required value before opening either destination. An empty
# optional key disables AI import and clears any previous runtime copy.
python3 -c '
import json, sys
from pathlib import Path

values = json.load(sys.stdin)
auth0 = values.get("auth0_mgmt_secret")
if not auth0:
    raise SystemExit("Missing or empty auth0_mgmt_secret in AWS Secrets Manager")
directory = Path(sys.argv[1])
(directory / "FLOWFORM_AUTH0_MGMT_SECRET").write_text(auth0, encoding="utf-8")
(directory / "FLOWFORM_OPENAI_API_KEY").write_text(values.get("openai_api_key") or "", encoding="utf-8")
' "$OUT_DIR" <<< "$APP_JSON"

# A fresh local database needs its own permission and submission signing keys.
# Persist them across --keep-data restarts. Copy the signing material into tmpfs alongside the database passwords.
signing_dir="${DEV_DIR}/secrets/signing"
if [[ ! -d "$signing_dir" ]]; then
  (cd "$PROJECT_ROOT/backend" && uv run --locked python -m scripts.generate_signing_keys --directory "$signing_dir" --key-id local)
fi
SIGNING_KEYS=(
  FLOWFORM_PERMISSION_SIGNING_SECRET
  FLOWFORM_SUBMISSION_SIGNING_PRIVATE_KEY
  FLOWFORM_SUBMISSION_VERIFICATION_KEYS
  FLOWFORM_SUBMISSION_SIGNING_KEY_ID
)
for key in "${SIGNING_KEYS[@]}"; do
  install -m 600 "$signing_dir/$key" "$OUT_DIR/$key"
done

# 644, not 600: the Postgres containers read these as the non-root
# postgres user during initdb. They're machine-local throwaways, and the
# 0711 runtime directory allows traversal only. Signing keys use mode 0600.
for name in "${DB_PASSWORD_NAMES[@]}"; do
  install -m 644 "${DEV_DIR}/secrets/${name}.dev.secret.txt" \
    "${OUT_DIR}/${name}"
done

# Verify every expected secret is a non-empty regular file before handing the
# directory to Compose. This prevents containers starting with a partial
# /run/secrets mount after an interrupted fetch.
expected=(
  "${SIGNING_KEYS[@]}"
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
