#!/usr/bin/env bash
# Run PostgreSQL tests against a throwaway server stored entirely in memory.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root/backend"
test_name="flowform-local-pytest-${BASHPID}"
test_password="$(openssl rand -hex 24)"
if [[ ${GITHUB_ACTIONS:-} == true ]]; then echo "::add-mask::$test_password"; fi
export POSTGRES_PASSWORD="$test_password"
docker run --rm -d --name "$test_name" --tmpfs /var/lib/postgresql/data -e POSTGRES_PASSWORD \
  -p 127.0.0.1::5432 --health-cmd 'pg_isready -h 127.0.0.1 -U postgres' --health-interval 1s --health-retries 30 postgres:17 >/dev/null
trap 'docker rm -f "$test_name" >/dev/null' EXIT
for (( i=0; i<40; i++ )); do
  if [[ "$(docker inspect --format '{{.State.Health.Status}}' "$test_name")" == healthy ]]; then break; fi
  sleep 1
done
if [[ "$(docker inspect --format '{{.State.Health.Status}}' "$test_name")" != healthy ]]; then
  echo "Disposable PostgreSQL did not become ready." >&2
  exit 1
fi
port="$(docker port "$test_name" 5432/tcp)"
export FLOWFORM_TEST_POSTGRES_URL="postgresql+asyncpg://postgres:$test_password@127.0.0.1:${port##*:}/postgres"
bash scripts/run-tests.sh --ai "$@"
