from litestar import Request, Response, Router, post
from litestar.datastructures import CacheControlHeader, State
from litestar.di import NamedDependency
from litestar.params import JSONBody

from app.api.guards import require_optional_user
from app.capabilities.respondents.service import COOKIE_MAX_AGE, COOKIE_NAME
from app.database.sessions import DbSession
from app.features.submission_sessions.schemas import CompleteSessionRequest, CompleteSessionResponse, StartSessionRequest, StartSessionResponse
from app.features.submission_sessions.service import SessionService
from app.models.schema.types import UserId


@post(opt={"optional_auth": True}, guards=[require_optional_user], cache_control=CacheControlHeader(no_store=True), request_max_body_size=4096)
async def start_session(
    data: JSONBody[StartSessionRequest],
    request: Request[UserId | None, dict, State],
    core_session: DbSession,
    submission_session_service: NamedDependency[SessionService],
) -> Response[StartSessionResponse]:
    result, recognition = await submission_session_service.start(core_session, request.user, data, request.cookies.get(COOKIE_NAME))
    response = Response(result, status_code=201)
    if recognition is not None:
        response.set_cookie(COOKIE_NAME, recognition, httponly=True, secure=True, samesite="lax", path="/respondent", max_age=COOKIE_MAX_AGE)
    return response


@post(
    "/current/complete", status_code=200, opt={"exclude_from_auth": True}, cache_control=CacheControlHeader(no_store=True), request_max_body_size=4096
)
async def complete_session(
    data: JSONBody[CompleteSessionRequest],
    core_session: DbSession,
    response_session: DbSession,
    submission_session_service: NamedDependency[SessionService],
) -> CompleteSessionResponse:
    return await submission_session_service.complete(core_session, response_session, data)


router = Router(path="/respondent/submission-sessions", route_handlers=[start_session, complete_session], tags=["Submission sessions"])
