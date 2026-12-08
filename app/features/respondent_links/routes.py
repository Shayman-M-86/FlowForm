"""Respondent link resolution and verification of an assigned account."""

from litestar import Request, Response, Router, post
from litestar.datastructures import CacheControlHeader, State
from litestar.params import JSONBody

from app.api.guards import require_optional_user, require_user
from app.capabilities.respondents.service import COOKIE_MAX_AGE, COOKIE_NAME
from app.database.sessions import DbSession
from app.features.respondent_links import service
from app.features.respondent_links.schemas import LinkRead, ResolvedLink, ResolveLinkRequest
from app.models.schema.types import UserId


@post("/resolve", status_code=200, opt={"optional_auth": True}, guards=[require_optional_user], cache_control=CacheControlHeader(no_store=True))
async def resolve_link(data: JSONBody[ResolveLinkRequest], request: Request[UserId | None, dict, State], core_session: DbSession) -> ResolvedLink:
    """Return the link, survey and published document when the caller may use it."""
    return await service.resolve_link(core_session, request.user, data.token)


@post("/verification/link", status_code=200, guards=[require_user], cache_control=CacheControlHeader(no_store=True))
async def verify_link(data: JSONBody[ResolveLinkRequest], request: Request[UserId, dict, State], core_session: DbSession) -> Response[LinkRead]:
    link, raw_token = await service.verify_link(core_session, request.user, data.token, request.cookies.get(COOKIE_NAME))
    response = Response(link)
    if raw_token is not None:
        response.set_cookie(COOKIE_NAME, raw_token, httponly=True, secure=True, samesite="lax", path="/respondent", max_age=COOKIE_MAX_AGE)
    return response


router = Router(path="/respondent/links", route_handlers=[resolve_link, verify_link], tags=["Respondent links"])
