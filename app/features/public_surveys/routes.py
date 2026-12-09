from litestar import Router, get

from app.api.pagination import DEFAULT_PAGE_SIZE, Page, PageNumber, PageSize
from app.database.sessions import DbSession
from app.features.public_surveys import service
from app.features.public_surveys.schemas import PublicSurveyRead


@get()
async def list_surveys(core_session: DbSession, page: PageNumber = 1, page_size: PageSize = DEFAULT_PAGE_SIZE) -> Page[PublicSurveyRead]:
    return await service.list_surveys(core_session, page, page_size)


router = Router(path="/respondent/surveys", route_handlers=[list_surveys], opt={"exclude_from_auth": True}, tags=["Public surveys"])
