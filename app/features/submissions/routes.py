from litestar import Response, Router, delete, get, post
from litestar.datastructures import CacheControlHeader
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission, require_user
from app.api.pagination import PageNumber, PageSize
from app.api.services import Service
from app.database.sessions import DbSession
from app.features.submissions.schemas import ExportResultsRequest, SubmissionResponse, SubmissionSessionPageResponse
from app.features.submissions.service import ResultService
from app.models.schema.types import PathProjectId, PathSubmissionSessionId, PathSurveyId

ROUTE = "/projects/{project_id:int}/surveys/{survey_id:int}"


@get(ROUTE + "/submissions", cache_control=CacheControlHeader(no_store=True))
async def list_sessions(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    core_session: DbSession,
    submission_result_service: Service[ResultService],
    page: PageNumber = 1,
    page_size: PageSize = 25,
) -> SubmissionSessionPageResponse:
    return await submission_result_service.list(core_session, project_id, survey_id, page, page_size)


# flowcheck: ignore[FF-C-004, FF-C-007] one result read must recover keys, decrypt and validate the pinned survey; these capability calls belong to that operation
@get(ROUTE + "/submissions/{session_id:uuid}/response", cache_control=CacheControlHeader(no_store=True))
async def get_response(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    session_id: PathSubmissionSessionId,
    core_session: DbSession,
    response_session: DbSession,
    submission_result_service: Service[ResultService],
) -> SubmissionResponse:
    return await submission_result_service.get(core_session, response_session, project_id, survey_id, session_id)


@post(ROUTE + "/submissions/export", status_code=200, cache_control=CacheControlHeader(no_store=True))
async def export_results(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    data: JSONBody[ExportResultsRequest],
    core_session: DbSession,
    response_session: DbSession,
    submission_result_service: Service[ResultService],
) -> Response[str]:
    exported = await submission_result_service.export(core_session, response_session, project_id, survey_id, data)
    return Response(
        content=exported.body, media_type=exported.media_type, headers={"Content-Disposition": f'attachment; filename="{exported.filename}"'}
    )


@delete(ROUTE + "/submissions/{session_id:uuid}", cache_control=CacheControlHeader(no_store=True))
async def delete_submission(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    session_id: PathSubmissionSessionId,
    core_session: DbSession,
    response_session: DbSession,
    submission_result_service: Service[ResultService],
) -> None:
    await submission_result_service.delete(core_session, response_session, project_id, survey_id, session_id)


router = Router(
    path="",
    route_handlers=[list_sessions, get_response, export_results, delete_submission],
    guards=[require_user, require_permission],
    opt={"permission": PERMISSIONS.submission.view, "resource": "survey", "fresh": True},
    tags=["Submission results"],
)
