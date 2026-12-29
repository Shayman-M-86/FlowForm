#!/usr/bin/env bash
# Populate a fresh local core database for an existing dev Auth0 identity.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
compose_file="$root/infra/containers/runtime/development/compose/compose.yml"
if [[ $# != 3 ]]; then
  echo "Usage: $0 'auth0|user-id' email@example.org <FlowForm UUID from the signed dev claim>" >&2
  exit 2
fi
export FLOWFORM_SECRET_DIR="${FLOWFORM_SECRET_DIR:-${XDG_RUNTIME_DIR:?}/flowform-secrets}"
docker compose -f "$compose_file" exec -T backend python - "$@" <<'PY'
import asyncio
import sys
from sqlalchemy.engine import make_url
from uuid import UUID

from app.core.settings import Settings
from app.database.native import NativeDatabase
from app.features.account.schemas import ProvisionUserRequest

async def provision():
    settings = Settings()
    database = settings.database.core
    if settings.flowform.env != "dev" or make_url(str(database.url.get_secret_value())).host != "postgres-core":
        raise SystemExit("Local Compose core only")
    identity = ProvisionUserRequest(auth0_user_id=sys.argv[1], email=sys.argv[2], email_verified=False)
    user_id = UUID(sys.argv[3])
    db = NativeDatabase(database)
    async with db.resources(), db.acquire() as conn, conn.transaction():
        await conn.execute(
            """INSERT INTO users (id, auth0_user_id, email, email_verified)
               VALUES ($1, $2, $3, false) ON CONFLICT DO NOTHING""",
            user_id, identity.auth0_user_id, identity.email,
        )
        if not await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM users WHERE id = $1 AND auth0_user_id = $2 AND email = $3)",
            user_id, identity.auth0_user_id, identity.email,
        ):
            raise SystemExit("A different local account already has this identity, email or UUID.")
    print("Fresh local profile is ready. Sign in to Studio and check email verification.")

asyncio.run(provision())
PY
