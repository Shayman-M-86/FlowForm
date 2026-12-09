"""Respondent resolution of survey links and public surveys. Each returns the
published document and a survey access token for submission start."""

from litestar import Request, Response, Router, post
from litestar.datastructures import CacheControlHeader, State
from litestar.di import NamedDependency
from litestar.params import JSONBody

from app.api.guards import require_optional_user
from app.database.sessions import DbSession
from app.features.respondent_links.schemas import ResolvedLink, ResolvedSurvey, ResolveLinkRequest, ResolvePublicSurveyRequest
from app.features.respondent_links.service import RespondentLinkService
from app.features.respondent_links.services.identity import COOKIE_MAX_AGE, COOKIE_NAME
from app.models.schema.types import UserId

RESOLUTION = {
    "status_code": 200,
    "opt": {"optional_auth": True},
    "guards": [require_optional_user],
    "cache_control": CacheControlHeader(no_store=True),
}


# flowcheck: ignore[FF-C-007] the one authorisation step for links: link checks, account binding and browser recognition, so submission start need not repeat them
@post("/links/resolve", **RESOLUTION)
async def resolve_link(
    data: JSONBody[ResolveLinkRequest],
    request: Request[UserId | None, dict, State],
    core_session: DbSession,
    respondent_link_service: NamedDependency[RespondentLinkService],
) -> Response[ResolvedLink]:
    """The link, survey, published document and access token, when the caller
    may use the link. An authenticated link needs its assigned account, which
    the first resolution binds."""
    resolved, recognition = await respondent_link_service.resolve_link(core_session, request.user, data.invitation, request.cookies.get(COOKIE_NAME))
    response = Response(resolved)
    if recognition is not None:
        response.set_cookie(COOKIE_NAME, recognition, httponly=True, secure=True, samesite="lax", path="/respondent", max_age=COOKIE_MAX_AGE)
    return response


# flowcheck: ignore[FF-C-007] the one authorisation step for public surveys: access checks and browser recognition, so submission start need not repeat them
@post("/public-surveys/resolve", **RESOLUTION)
async def resolve_public_survey(
    data: JSONBody[ResolvePublicSurveyRequest],
    request: Request[UserId | None, dict, State],
    core_session: DbSession,
    respondent_link_service: NamedDependency[RespondentLinkService],
) -> Response[ResolvedSurvey]:
    """A public survey's published document and access token."""
    resolved, recognition = await respondent_link_service.resolve_public(
        core_session, request.user, data.public_slug, request.cookies.get(COOKIE_NAME)
    )
    response = Response(resolved)
    if recognition is not None:
        response.set_cookie(COOKIE_NAME, recognition, httponly=True, secure=True, samesite="lax", path="/respondent", max_age=COOKIE_MAX_AGE)
    return response


router = Router(path="/respondent", route_handlers=[resolve_link, resolve_public_survey], tags=["Respondent links"])
