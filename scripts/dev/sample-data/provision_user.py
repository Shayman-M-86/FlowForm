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
