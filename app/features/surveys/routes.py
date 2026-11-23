"""Survey routes.

Mounted by ``app/api/routes.py`` under ``/projects/{project_id:int}/surveys``
on a router that carries the permission guard. Routes only declare the
permission they need.
"""

from litestar import get

from app.api.guards.permissions.permission_set import PERMISSIONS
from app.features.surveys import service
from app.features.surveys.schemas import SurveyRead
from app.models.schema.types import DatabaseId


@get(
    "/{survey_id:int}",
    opt={"permission": PERMISSIONS.survey.view, "resource": "survey"},
)
async def get_survey(project_id: DatabaseId, survey_id: DatabaseId) -> SurveyRead:
    return await service.get_survey(project_id, survey_id)


routes = [get_survey]
