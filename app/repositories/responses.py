"""Write, read and delete response rows by locator; never resolve core identities."""

from collections.abc import Collection

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import EncryptedResponse
from app.models.schema.survey_document.validation.submissions import MAX_REVISION
from app.models.schema.types import ProtocolVersion, ResponseLocator, SnapshotRevision


async def save_snapshot(
    session: AsyncSession, locator: ResponseLocator, protocol: ProtocolVersion, revision: SnapshotRevision, payload: bytes
) -> int | None:
    """The revision written, or None when the stored snapshot is not older or
    belongs to another protocol version: the one conditional write a save makes."""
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


async def revision(session: AsyncSession, locator: ResponseLocator) -> tuple[int, int] | None:
    row = (
        await session.execute(
            select(EncryptedResponse.protocol_version, EncryptedResponse.revision).where(EncryptedResponse.response_locator == locator)
        )
    ).one_or_none()
    return None if row is None else (row.protocol_version, row.revision)


async def get_response(session: AsyncSession, locator: ResponseLocator) -> EncryptedResponse | None:
    return await session.scalar(select(EncryptedResponse).where(EncryptedResponse.response_locator == locator))


async def get_responses(session: AsyncSession, locators: Collection[ResponseLocator]) -> dict[bytes, EncryptedResponse]:
    """The stored responses among ``locators``, by locator: one read for an export batch."""
    rows = await session.scalars(select(EncryptedResponse).where(EncryptedResponse.response_locator.in_(locators)))
    return {bytes(row.response_locator): row for row in rows}


async def delete_response(session: AsyncSession, locator: ResponseLocator) -> None:
    await session.execute(delete(EncryptedResponse).where(EncryptedResponse.response_locator == locator))


async def erase_response(session: AsyncSession, locator: ResponseLocator, protocol: ProtocolVersion) -> None:
    """Erase ciphertext and block outstanding stateless save tokens permanently.

    A one-byte marker at the maximum revision satisfies table constraints and
    cannot pass a save's strictly-greater-revision condition. Upsert also
    handles sessions which have not saved yet and concurrent in-flight saves.
    """
    statement = insert(EncryptedResponse).values(
        response_locator=locator,
        protocol_version=protocol,
        revision=MAX_REVISION,
        encrypted_payload=b"\x00",
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[EncryptedResponse.response_locator],
            set_={"revision": MAX_REVISION, "encrypted_payload": b"\x00"},
        )
    )
