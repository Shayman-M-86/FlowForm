"""Respondent routes, public by design: the signed invitation, the survey access
token, the submission token or the completion token is the authority, not a
project permission. Resolution of a survey link or public survey returns the
published document and a survey access token for submission start."""

from litestar import Request, Response, Router, get, post, put
from litestar.datastructures import CacheControlHeader, State
from litestar.params import JSONBody

from app.api.guards import require_optional_user
from app.api.pagination import DEFAULT_PAGE_SIZE, PageNumber, PageSize
from app.api.services import Service
from app.database.sessions import DbSession
from app.features.respondent.schemas import (
    CompleteSessionRequest,
    CompleteSessionResponse,
    PublicSurveyPageResponse,
    ResolvedSurveyResponse,
    ResolveLinkRequest,
    ResolvePublicSurveyRequest,
    SavedSnapshotResponse,
    SaveSnapshotRequest,
    StartSessionRequest,
    StartSessionResponse,
)
from app.features.respondent.services import resolution
from app.features.respondent.services.identity import COOKIE_MAX_AGE, COOKIE_NAME
from app.features.respondent.services.resolution import RespondentLinkService
from app.features.respondent.services.sessions import SessionService
from app.features.respondent.services.snapshots import SnapshotService
from app.models.schema.survey_document.validation.submissions import MAX_REQUEST_BYTES
from app.models.schema.types import UserId

RESOLUTION = {
    "status_code": 200,
    "opt": {"optional_auth": True},
    "guards": [require_optional_user],
    "cache_control": CacheControlHeader(no_store=True),
}


ROUTE = "/respondent"


# flowcheck: ignore[FF-C-004, FF-C-007] the one authorisation step for links: link checks, account binding and browser recognition, so submission start need not repeat them
@post(ROUTE + "/links/resolve", **RESOLUTION)
async def resolve_link(
    data: JSONBody[ResolveLinkRequest],
    request: Request[UserId | None, dict, State],
    core_session: DbSession,
    respondent_link_service: Service[RespondentLinkService],
) -> Response[ResolvedSurveyResponse]:
    """The survey, published document and access token, when the caller
    may use the link. An authenticated link needs its assigned account, which
    the first resolution binds."""
    resolved, recognition = await respondent_link_service.resolve_link(core_session, request.user, data.invitation, request.cookies.get(COOKIE_NAME))
    response = Response(resolved)
    if recognition is not None:
        response.set_cookie(COOKIE_NAME, recognition, httponly=True, secure=True, samesite="lax", path="/respondent", max_age=COOKIE_MAX_AGE)
    return response


# flowcheck: ignore[FF-C-004, FF-C-007] the one authorisation step for public surveys: access checks and browser recognition, so submission start need not repeat them
@post(ROUTE + "/public-surveys/resolve", **RESOLUTION)
async def resolve_public_survey(
    data: JSONBody[ResolvePublicSurveyRequest],
    request: Request[UserId | None, dict, State],
    core_session: DbSession,
    respondent_link_service: Service[RespondentLinkService],
) -> Response[ResolvedSurveyResponse]:
    """A public survey's published document and access token."""
    resolved, recognition = await respondent_link_service.resolve_public(
        core_session, request.user, data.public_slug, request.cookies.get(COOKIE_NAME)
    )
    response = Response(resolved)
    if recognition is not None:
        response.set_cookie(COOKIE_NAME, recognition, httponly=True, secure=True, samesite="lax", path="/respondent", max_age=COOKIE_MAX_AGE)
    return response


resolution_router = Router(path="", route_handlers=[resolve_link, resolve_public_survey], tags=["Respondent links"])


@get(ROUTE + "/surveys")
async def list_surveys(core_session: DbSession, page: PageNumber = 1, page_size: PageSize = DEFAULT_PAGE_SIZE) -> PublicSurveyPageResponse:
    return await resolution.list_public_surveys(core_session, page, page_size)


catalogue_router = Router(path="", route_handlers=[list_surveys], opt={"exclude_from_auth": True}, tags=["Public surveys"])


# flowcheck: ignore[FF-C-004, FF-C-007] access verification, session key material and credential issuance are required parts of the same atomic session start
@post(
    ROUTE + "/submission-sessions",
    opt={"optional_auth": True},
    guards=[require_optional_user],
    cache_control=CacheControlHeader(no_store=True),
    request_max_body_size=4096,
)
async def start_session(
    data: JSONBody[StartSessionRequest],
    request: Request[UserId | None, dict, State],
    core_session: DbSession,
    submission_session_service: Service[SessionService],
) -> StartSessionResponse:
    """Start a session from a survey access token. Access bound to an account
    needs that account signed in."""
    return await submission_session_service.start(core_session, request.user, data)


@post(
    ROUTE + "/submission-sessions/current/complete",
    status_code=200,
    opt={"exclude_from_auth": True},
    cache_control=CacheControlHeader(no_store=True),
    request_max_body_size=4096,
)
async def complete_session(
    data: JSONBody[CompleteSessionRequest],
    core_session: DbSession,
    response_session: DbSession,
    submission_session_service: Service[SessionService],
) -> CompleteSessionResponse:
    return await submission_session_service.complete(core_session, response_session, data)


session_router = Router(path="", route_handlers=[start_session, complete_session], tags=["Submission sessions"])


# flowcheck: ignore[FF-C-007] this save verifies its credential and every supported answer type before encryption and its one conditional write
@put(
    ROUTE + "/submission-sessions/current/snapshot",
    opt={"exclude_from_auth": True},
    request_max_body_size=MAX_REQUEST_BYTES,
    cache_control=CacheControlHeader(no_store=True),
)
async def save_snapshot(
    data: JSONBody[SaveSnapshotRequest], response_session: DbSession, snapshot_service: Service[SnapshotService]
) -> SavedSnapshotResponse:
    return await snapshot_service.save(response_session, data)


snapshot_router = Router(path="", route_handlers=[save_snapshot], tags=["Submission snapshots"])
