"""Write, read and delete response rows by locator; never resolve core identities."""

from collections.abc import Collection

from sqlalchemy import bindparam, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import ReturningInsert

from app.models.orm import EncryptedResponse
from app.models.schema.limits import MAX_REVISION
from app.models.schema.types import ProtocolVersion, ResponseLocator, SnapshotRevision


def save_snapshot_statement() -> ReturningInsert[SnapshotRevision]:
    """The upsert's conflict clause refers to the insert it extends."""
    statement = insert(EncryptedResponse).values(
        response_locator=bindparam("locator"),
        protocol_version=bindparam("protocol"),
        revision=bindparam("revision"),
        encrypted_payload=bindparam("payload"),
    )
    return (
        statement.on_conflict_do_update(
            index_elements=[EncryptedResponse.response_locator],
            set_={
                "protocol_version": statement.excluded.protocol_version,
                "revision": statement.excluded.revision,
                "encrypted_payload": statement.excluded.encrypted_payload,
            },
            where=(statement.excluded.revision > EncryptedResponse.revision)
            & (statement.excluded.protocol_version == EncryptedResponse.protocol_version),
        )
        .returning(EncryptedResponse.revision)
        .execution_options(dml_strategy="orm")
    )


_SAVE_SNAPSHOT = save_snapshot_statement()


async def save_snapshot(
    session: AsyncSession, locator: ResponseLocator, protocol: ProtocolVersion, revision: SnapshotRevision, payload: bytes
) -> int | None:
    """The revision written, or None when the stored snapshot is not older or
    belongs to another protocol version: the one conditional write a save makes."""
    return await session.scalar(_SAVE_SNAPSHOT, {"locator": locator, "protocol": protocol, "revision": revision, "payload": payload})


_REVISION = select(EncryptedResponse.protocol_version, EncryptedResponse.revision).where(EncryptedResponse.response_locator == bindparam("locator"))


async def revision(session: AsyncSession, locator: ResponseLocator) -> tuple[int, int] | None:
    row = (await session.execute(_REVISION, {"locator": locator})).one_or_none()
    return None if row is None else (row.protocol_version, row.revision)


_GET_RESPONSE = select(EncryptedResponse).where(EncryptedResponse.response_locator == bindparam("locator"))


async def get_response(session: AsyncSession, locator: ResponseLocator) -> EncryptedResponse | None:
    return await session.scalar(_GET_RESPONSE, {"locator": locator})


_GET_RESPONSES = select(EncryptedResponse).where(EncryptedResponse.response_locator.in_(bindparam("locators", expanding=True)))


async def get_responses(session: AsyncSession, locators: Collection[ResponseLocator]) -> dict[bytes, EncryptedResponse]:
    """The stored responses among ``locators``, by locator: one read for an export batch."""
    rows = await session.scalars(_GET_RESPONSES, {"locators": list(locators)})
    return {bytes(row.response_locator): row for row in rows}


_DELETE_RESPONSE = (
    delete(EncryptedResponse).where(EncryptedResponse.response_locator == bindparam("locator")).execution_options(synchronize_session=False)
)


async def delete_response(session: AsyncSession, locator: ResponseLocator) -> None:
    await session.execute(_DELETE_RESPONSE, {"locator": locator})


_ERASE_RESPONSE = (
    insert(EncryptedResponse)
    .values(response_locator=bindparam("locator"), protocol_version=bindparam("protocol"), revision=MAX_REVISION, encrypted_payload=b"\x00")
    .on_conflict_do_update(
        index_elements=[EncryptedResponse.response_locator],
        set_={"revision": MAX_REVISION, "encrypted_payload": b"\x00"},
    )
    .execution_options(dml_strategy="orm")
)


async def erase_response(session: AsyncSession, locator: ResponseLocator, protocol: ProtocolVersion) -> None:
    """Erase ciphertext and block outstanding stateless save tokens permanently.

    A one-byte marker at the maximum revision satisfies table constraints and
    cannot pass a save's strictly-greater-revision condition. Upsert also
    handles sessions which have not saved yet and concurrent in-flight saves.
    """
    await session.execute(_ERASE_RESPONSE, {"locator": locator, "protocol": protocol})
