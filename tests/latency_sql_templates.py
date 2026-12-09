"""Test-only snapshot SQL alternatives; all retain the conditional write."""

from typing import cast

from sqlalchemy import Table, bindparam
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import EncryptedResponse
from app.models.schema.types import ProtocolVersion, ResponseLocator, SnapshotRevision

_INSERT = insert(EncryptedResponse).values(
    response_locator=bindparam("incoming_locator"),
    protocol_version=bindparam("incoming_protocol"),
    revision=bindparam("incoming_revision"),
    encrypted_payload=bindparam("incoming_payload"),
)
SAVE_SNAPSHOT = _INSERT.on_conflict_do_update(
    index_elements=[EncryptedResponse.response_locator],
    set_={
        "protocol_version": _INSERT.excluded.protocol_version,
        "revision": _INSERT.excluded.revision,
        "encrypted_payload": _INSERT.excluded.encrypted_payload,
    },
    where=(_INSERT.excluded.revision > EncryptedResponse.revision) & (_INSERT.excluded.protocol_version == EncryptedResponse.protocol_version),
).returning(EncryptedResponse.revision)

_TABLE = cast(Table, EncryptedResponse.__table__)
_CORE_INSERT = insert(_TABLE).values(
    response_locator=bindparam("incoming_locator"),
    protocol_version=bindparam("incoming_protocol"),
    revision=bindparam("incoming_revision"),
    encrypted_payload=bindparam("incoming_payload"),
)
CORE_SAVE_SNAPSHOT = _CORE_INSERT.on_conflict_do_update(
    index_elements=[_TABLE.c.response_locator],
    set_={
        "protocol_version": _CORE_INSERT.excluded.protocol_version,
        "revision": _CORE_INSERT.excluded.revision,
        "encrypted_payload": _CORE_INSERT.excluded.encrypted_payload,
    },
    where=(_CORE_INSERT.excluded.revision > _TABLE.c.revision) & (_CORE_INSERT.excluded.protocol_version == _TABLE.c.protocol_version),
).returning(_TABLE.c.revision)

# Fixed PostgreSQL/asyncpg SQL. Values are always separate positional bindings;
# this intentionally tests a dialect-specific path without compiling per save.
DRIVER_SAVE_SNAPSHOT = """
INSERT INTO encrypted_responses (response_locator, protocol_version, revision, encrypted_payload)
VALUES ($1::BYTEA, $2::SMALLINT, $3::BIGINT, $4::BYTEA)
ON CONFLICT (response_locator) DO UPDATE
SET protocol_version = excluded.protocol_version,
    revision = excluded.revision,
    encrypted_payload = excluded.encrypted_payload
WHERE excluded.revision > encrypted_responses.revision
  AND excluded.protocol_version = encrypted_responses.protocol_version
RETURNING encrypted_responses.revision
"""


async def reusable_upsert(
    session: AsyncSession, locator: ResponseLocator, protocol: ProtocolVersion, revision: SnapshotRevision, payload: bytes
) -> int | None:
    return await session.scalar(
        SAVE_SNAPSHOT,
        {"incoming_locator": locator, "incoming_protocol": protocol, "incoming_revision": revision, "incoming_payload": payload},
    )


async def core_upsert(
    session: AsyncSession, locator: ResponseLocator, protocol: ProtocolVersion, revision: SnapshotRevision, payload: bytes
) -> int | None:
    connection = await session.connection()
    return await connection.scalar(
        CORE_SAVE_SNAPSHOT,
        {"incoming_locator": locator, "incoming_protocol": protocol, "incoming_revision": revision, "incoming_payload": payload},
    )


async def driver_upsert(
    session: AsyncSession, locator: ResponseLocator, protocol: ProtocolVersion, revision: SnapshotRevision, payload: bytes
) -> int | None:
    connection = await session.connection()
    result = await connection.exec_driver_sql(DRIVER_SAVE_SNAPSHOT, (locator, protocol, revision, payload))
    return result.scalar_one_or_none()


UPSERT_VARIANTS = {"reusable": reusable_upsert, "core": core_upsert, "driver": driver_upsert}
