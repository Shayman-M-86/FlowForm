"""User identity and verification shared by account workflows."""

import msgspec
from asyncpg import Connection

from app.models.schema.types import Auth0UserId, Email, UserId


class Identity(msgspec.Struct, frozen=True):
    auth0_user_id: Auth0UserId
    email: Email
    email_verified: bool


_GET_IDENTITY = "SELECT auth0_user_id, email, email_verified FROM users WHERE id = $1"


async def get_identity(conn: Connection, user_id: UserId) -> Identity | None:
    row = await conn.fetchrow(_GET_IDENTITY, user_id)
    return None if row is None else Identity(**row)


# Do not carry verification across a concurrent change of address.
_SET_EMAIL_VERIFIED = "UPDATE users SET email_verified = true WHERE id = $1 AND email = $2"


async def set_email_verified(conn: Connection, user_id: UserId, email: Email) -> None:
    await conn.execute(_SET_EMAIL_VERIFIED, user_id, email)
