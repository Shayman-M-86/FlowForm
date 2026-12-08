"""Only the conditional response write. No core reads or historical payload reads."""

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import EncryptedResponse
from app.models.schema.types import ProtocolVersion, ResponseLocator, SnapshotRevision


async def upsert(
    session: AsyncSession, locator: ResponseLocator, protocol: ProtocolVersion, revision: SnapshotRevision, payload: bytes
) -> int | None:
    statement = insert(EncryptedResponse).values(response_locator=locator, protocol_version=protocol, revision=revision, encrypted_payload=payload)
    statement = statement.on_conflict_do_update(
        index_elements=[EncryptedResponse.response_locator],
        set_={
            "protocol_version": statement.excluded.protocol_version,
            "revision": statement.excluded.revision,
            "encrypted_payload": statement.excluded.encrypted_payload,
        },
        where=(statement.excluded.revision > EncryptedResponse.revision)
        & (statement.excluded.protocol_version == EncryptedResponse.protocol_version),
    ).returning(EncryptedResponse.revision)
    return await session.scalar(statement)
