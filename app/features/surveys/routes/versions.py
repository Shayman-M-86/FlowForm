"""Survey versions, addressed by their number within the survey: drafting,
publishing and archiving them."""

from litestar import Request, Router, get, post, put
from litestar.datastructures import State
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission
from app.api.services import Service
from app.database.sessions import DbSession
from app.features.surveys.schemas import CreateVersionRequest, SaveContentRequest, VersionDetailResponse
from app.features.surveys.services import versions as service
from app.features.surveys.services.versions import SurveyPublishService
from app.models.schema.shared_models import VersionResponse
from app.models.schema.types import PathProjectId, PathSurveyId, PathVersionNumber, UserId

ROUTE = "/projects/{project_id:int}/surveys/{survey_id:int}"


@get(ROUTE + "/versions", opt={"permission": PERMISSIONS.survey.view})
async def list_versions(project_id: PathProjectId, survey_id: PathSurveyId, core_session: DbSession) -> list[VersionResponse]:
    return await service.list_versions(core_session, survey_id)


@post(ROUTE + "/versions", opt={"permission": PERMISSIONS.survey.create})
async def create_version(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
    data: JSONBody[CreateVersionRequest | None] = None,
) -> VersionResponse:
    """A new draft: empty, or a copy of the content of version ``copy_from``."""
    return await service.create_version(core_session, request.user, survey_id, data)


@get(ROUTE + "/versions/{version_number:int}", opt={"permission": PERMISSIONS.survey.view})
async def get_version(
    project_id: PathProjectId, survey_id: PathSurveyId, version_number: PathVersionNumber, core_session: DbSession
) -> VersionDetailResponse:
    return await service.get_version(core_session, survey_id, version_number)


@put(ROUTE + "/versions/{version_number:int}/content", opt={"permission": PERMISSIONS.survey.edit})
async def save_content(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    version_number: PathVersionNumber,
    data: JSONBody[SaveContentRequest],
    core_session: DbSession,
) -> VersionResponse:
    return await service.save_content(core_session, survey_id, version_number, data)


# flowcheck: ignore[FF-C-007] publishing compiles the version's answer definitions once (one case per answer type) so that session starts copy them instead
@post(
    ROUTE + "/versions/{version_number:int}/publish",
    status_code=200,
    opt={"permission": PERMISSIONS.survey.publish},
)
async def publish_version(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    version_number: PathVersionNumber,
    core_session: DbSession,
    survey_publish_service: Service[SurveyPublishService],
) -> VersionResponse:
    return await survey_publish_service.publish_version(core_session, survey_id, version_number)


@post(
    ROUTE + "/versions/{version_number:int}/archive",
    status_code=200,
    opt={"permission": PERMISSIONS.survey.archive},
)
async def archive_version(
    project_id: PathProjectId, survey_id: PathSurveyId, version_number: PathVersionNumber, core_session: DbSession
) -> VersionResponse:
    return await service.archive_version(core_session, survey_id, version_number)


router = Router(
    path="",
    route_handlers=[list_versions, create_version, get_version, save_content, publish_version, archive_version],
    guards=[require_permission],
    tags=["Survey versions"],
)
