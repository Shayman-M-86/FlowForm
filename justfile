# Run the analyser with the API's interpreter from any checkout subdirectory.
[positional-arguments]
flowcheck *args:
    #!/usr/bin/env bash
    set -euo pipefail
    root="$PWD/backend"
    args=()
    previous=""
    for arg in "$@"; do
        case "$previous" in
            --base|--output|--root) ;;
            *)
                case "$arg" in
                    backend/app|backend/app/*|./backend/app/*) arg="${arg#*backend/}" ;;
                    "$root"/app/*) arg="${arg#"$root"/}" ;;
                esac ;;
        esac
        args+=("$arg")
        previous="$arg"
    done
    set -- "${args[@]}"
    cd "$root"
    exec uv run --locked --group flowcheck flowcheck "$@"

# Regenerate both fresh-install database snapshots.
schema:
    uv run --locked --directory backend python -m scripts.export_schema

# Verify both database snapshots without writing.
schema-check:
    uv run --locked --directory backend python -m scripts.export_schema --check

# Run the same PostgreSQL-backed tests as CI. Paths are relative to backend/.
[positional-arguments]
test *args:
    bash scripts/dev/test-local-api.sh "$@"

# Run all backend gates or select lint, format, types or architecture.
[positional-arguments]
check *gates:
    bash backend/scripts/run-checks.sh "$@"

security:
    bash backend/scripts/run_backend_security.sh

# Verify the API specification and generated frontend contracts.
contracts:
    bash scripts/ci/sync-openapi.sh --check

# Test the Auth0 Post-Login Action offline.
auth0:
    node --test infra/auth0/provision-user.test.cjs

# Regenerate OpenAPI and all derived frontend contracts.
generate:
    bash scripts/ci/sync-openapi.sh

[positional-arguments]
profile-api *args:
    PYTHONPATH=../tools/api-performance uv run --locked --directory backend python -m api_performance "$@"

install-hooks:
    git config core.hooksPath .githooks

compose := "infra/containers/runtime/development/compose/compose.yml"

# Start the local backend stack and Studio, keeping existing database data.
dev:
    #!/usr/bin/env bash
    set -euo pipefail
    export AWS_PROFILE="${AWS_PROFILE:-flowform-dev}"
    bash scripts/dev/ensure-aws-session.sh
    pnpm --dir frontend install --frozen-lockfile
    node scripts/dev/check-auth-config.mjs
    bash scripts/dev/start-dev-stack.sh --keep-data
    exec pnpm --dir frontend run dev:studio

stop:
    FLOWFORM_SECRET_DIR="${FLOWFORM_SECRET_DIR:-${XDG_RUNTIME_DIR:?}/flowform-secrets}" docker compose -f {{compose}} down

[positional-arguments]
provision-user subject email uuid:
    FLOWFORM_SECRET_DIR="${FLOWFORM_SECRET_DIR:-${XDG_RUNTIME_DIR:?}/flowform-secrets}" docker compose -f {{compose}} exec -T backend python - "$@" < scripts/dev/sample-data/provision_user.py

[positional-arguments]
sample mode="both" *args:
    uv run --locked --directory backend python ../scripts/dev/sample-data/sample.py "$@"

[positional-arguments]
bootstrap *args:
    : "${FLOWFORM_DEV_ACCESS_TOKEN:?Set FLOWFORM_DEV_ACCESS_TOKEN to your Studio development API access token}"
    bash scripts/dev/start-dev-stack.sh "$@"
    just sample both
    env -u FLOWFORM_DEV_ACCESS_TOKEN pnpm --dir frontend run dev:studio
