"""Encrypted responses keyed only by locator."""

from collections.abc import Collection

from asyncpg import Connection

from app.models.schema.limits import MAX_REVISION
from app.models.schema.stored_response import StoredResponse
from app.models.schema.types import ProtocolVersion, ResponseLocator, SnapshotRevision

_SAVE_SNAPSHOT = """
    INSERT INTO encrypted_responses (response_locator, protocol_version, revision, encrypted_payload)
    VALUES ($1, $2, $3, $4)
    ON CONFLICT (response_locator) DO UPDATE
    SET revision = excluded.revision, encrypted_payload = excluded.encrypted_payload
    WHERE excluded.revision > encrypted_responses.revision
      AND excluded.protocol_version = encrypted_responses.protocol_version
    RETURNING encrypted_responses.revision
"""


async def save_snapshot(
    conn: Connection, locator: ResponseLocator, protocol: ProtocolVersion, revision: SnapshotRevision, payload: bytes
) -> int | None:
    return await conn.fetchval(_SAVE_SNAPSHOT, locator, protocol, revision, payload)


_REVISION = "SELECT protocol_version, revision FROM encrypted_responses WHERE response_locator = $1"


async def revision(conn: Connection, locator: ResponseLocator) -> tuple[int, int] | None:
    row = await conn.fetchrow(_REVISION, locator)
    return None if row is None else (row[0], row[1])


_RESPONSE = "SELECT response_locator, protocol_version, revision, encrypted_payload FROM encrypted_responses WHERE response_locator "
_GET_RESPONSE = _RESPONSE + "= $1"


async def get_response(conn: Connection, locator: ResponseLocator) -> StoredResponse | None:
    row = await conn.fetchrow(_GET_RESPONSE, locator)
    return None if row is None else StoredResponse(**row)


_GET_RESPONSES = _RESPONSE + "= ANY($1::bytea[])"


async def get_responses(conn: Connection, locators: Collection[ResponseLocator]) -> dict[bytes, StoredResponse]:
    rows = await conn.fetch(_GET_RESPONSES, list(locators))
    return {row["response_locator"]: StoredResponse(**row) for row in rows}


_DELETE_RESPONSE = "DELETE FROM encrypted_responses WHERE response_locator = $1"


async def delete_response(conn: Connection, locator: ResponseLocator) -> None:
    await conn.execute(_DELETE_RESPONSE, locator)


_ERASE_RESPONSE = """
    INSERT INTO encrypted_responses (response_locator, protocol_version, revision, encrypted_payload)
    VALUES ($1, $2, $3, $4)
    ON CONFLICT (response_locator) DO UPDATE
    SET revision = excluded.revision, encrypted_payload = excluded.encrypted_payload
"""


async def erase_response(conn: Connection, locator: ResponseLocator, protocol: ProtocolVersion) -> None:
    """The maximum revision blocks even outstanding save tokens from recreating erased data."""
    await conn.execute(_ERASE_RESPONSE, locator, protocol, MAX_REVISION, b"\x00")
