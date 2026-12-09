from sqlalchemy.ext.asyncio import AsyncSession

from app.api.pagination import Page, offset
from app.features.public_surveys import repository
from app.features.public_surveys.schemas import PublicSurveyRead


async def list_surveys(session: AsyncSession, page: int, page_size: int) -> Page[PublicSurveyRead]:
    records = await repository.list_public(session, offset(page, page_size), page_size)
    total = await repository.count_public(session)
    return Page(items=[PublicSurveyRead.model_validate(record) for record in records], total=total, page=page, page_size=page_size)
