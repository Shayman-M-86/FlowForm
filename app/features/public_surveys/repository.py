from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import Survey


async def list_public(session: AsyncSession, offset: int, limit: int) -> list[Survey]:
    return list(await session.scalars(select(Survey).where(Survey.visibility == "public").order_by(Survey.id).offset(offset).limit(limit)))


async def count_public(session: AsyncSession) -> int:
    return await session.scalar(select(func.count()).select_from(Survey).where(Survey.visibility == "public")) or 0
