from litestar import Request, Router, post
from litestar.datastructures import CacheControlHeader, State
from litestar.di import NamedDependency
from litestar.params import JSONBody

from app.api.guards import require_optional_user
from app.database.sessions import DbSession
from app.features.submission_sessions.schemas import CompleteSessionRequest, CompleteSessionResponse, StartSessionRequest, StartSessionResponse
from app.features.submission_sessions.service import SessionService
from app.models.schema.types import UserId


# flowcheck: ignore[FF-C-007] access verification, key provisioning and credential issuance are required parts of the same atomic session start
@post(opt={"optional_auth": True}, guards=[require_optional_user], cache_control=CacheControlHeader(no_store=True), request_max_body_size=4096)
async def start_session(
    data: JSONBody[StartSessionRequest],
    request: Request[UserId | None, dict, State],
    core_session: DbSession,
    submission_session_service: NamedDependency[SessionService],
) -> StartSessionResponse:
    """Start a session from a survey access token. Access bound to an account
    needs that account signed in."""
    return await submission_session_service.start(core_session, request.user, data)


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
