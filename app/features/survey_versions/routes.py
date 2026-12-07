"""Survey versions, addressed by their number within the survey."""

from litestar import Request, Router, get, post, put
from litestar.datastructures import State
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission
from app.database.sessions import DbSession
from app.features.survey_versions import service
from app.features.survey_versions.schemas import CreateVersionRequest, SaveContentRequest, VersionDetail
from app.models.schema.survey_versions import VersionRead
from app.models.schema.types import PathProjectId, PathSurveyId, PathVersionNumber, UserId


@get(opt={"permission": PERMISSIONS.survey.view})
async def list_versions(project_id: PathProjectId, survey_id: PathSurveyId, core_session: DbSession) -> list[VersionRead]:
    return await service.list_versions(core_session, survey_id)


@post(opt={"permission": PERMISSIONS.survey.create})
async def create_version(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
    data: JSONBody[CreateVersionRequest | None] = None,
) -> VersionRead:
    """A new draft: empty, or a copy of the content of version ``copy_from``."""
    return await service.create_version(core_session, request.user, survey_id, data)


@get("/{version_number:int}", opt={"permission": PERMISSIONS.survey.view})
async def get_version(
    project_id: PathProjectId, survey_id: PathSurveyId, version_number: PathVersionNumber, core_session: DbSession
) -> VersionDetail:
    return await service.get_version(core_session, survey_id, version_number)


@put("/{version_number:int}/content", opt={"permission": PERMISSIONS.survey.edit})
async def save_content(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    version_number: PathVersionNumber,
    data: JSONBody[SaveContentRequest],
    core_session: DbSession,
) -> VersionRead:
    return await service.save_content(core_session, survey_id, version_number, data)


router = Router(
    path="/projects/{project_id:int}/surveys/{survey_id:int}/versions",
    route_handlers=[list_versions, create_version, get_version, save_content],
    guards=[require_permission],
    tags=["Survey versions"],
)
