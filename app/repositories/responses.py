"""Read/delete response rows by recovered locator; never resolve core identities."""

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import EncryptedResponse
from app.models.schema.types import ResponseLocator


async def revision(session: AsyncSession, locator: ResponseLocator) -> tuple[int, int] | None:
    row = (
        await session.execute(
            select(EncryptedResponse.protocol_version, EncryptedResponse.revision).where(EncryptedResponse.response_locator == locator)
        )
    ).one_or_none()
    return None if row is None else (row.protocol_version, row.revision)


async def get_response(session: AsyncSession, locator: ResponseLocator) -> EncryptedResponse | None:
    return await session.scalar(select(EncryptedResponse).where(EncryptedResponse.response_locator == locator))


async def delete_response(session: AsyncSession, locator: ResponseLocator) -> None:
    await session.execute(delete(EncryptedResponse).where(EncryptedResponse.response_locator == locator))
