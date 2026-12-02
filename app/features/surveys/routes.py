"""Survey routes and their feature-owned router configuration."""

from litestar import Router, get

from app.api.guards.permissions.guard import require_permission
from app.api.guards.permissions.permission_set import PERMISSIONS
from app.features.surveys import service
from app.features.surveys.schemas import SurveyRead
from app.models.schema.types import PathProjectId, PathSurveyId


@get(
    "/{survey_id:int}",
    opt={"permission": PERMISSIONS.survey.view, "resource": "survey"},
)
async def get_survey(project_id: PathProjectId, survey_id: PathSurveyId) -> SurveyRead:
    return await service.get_survey(project_id, survey_id)


router = Router(
    path="/projects/{project_id:int}/surveys",
    route_handlers=[get_survey],
    guards=[require_permission],
    tags=["Surveys"],
)
