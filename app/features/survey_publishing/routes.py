"""Publishing and archiving survey versions, addressed by their number within the survey."""

from litestar import Router, post

from app.api.guards import PERMISSIONS, require_permission
from app.database.sessions import DbSession
from app.features.survey_publishing import service
from app.models.schema.survey_versions import VersionRead
from app.models.schema.types import PathProjectId, PathSurveyId, PathVersionNumber


@post("/{version_number:int}/publish", status_code=200, opt={"permission": PERMISSIONS.survey.publish})
async def publish_version(
    project_id: PathProjectId, survey_id: PathSurveyId, version_number: PathVersionNumber, core_session: DbSession
) -> VersionRead:
    return await service.publish_version(core_session, survey_id, version_number)


@post("/{version_number:int}/archive", status_code=200, opt={"permission": PERMISSIONS.survey.archive})
async def archive_version(
    project_id: PathProjectId, survey_id: PathSurveyId, version_number: PathVersionNumber, core_session: DbSession
) -> VersionRead:
    return await service.archive_version(core_session, survey_id, version_number)


router = Router(
    path="/projects/{project_id:int}/surveys/{survey_id:int}/versions",
    route_handlers=[publish_version, archive_version],
    guards=[require_permission],
    tags=["Survey versions"],
)
