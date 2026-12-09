"""Surveys within a project. Listing and creating are granted by the project
role; operations on one survey also by the member's role on that survey.
Generating a draft with AI needs only a user."""

from litestar import Request, Router, delete, get, patch, post
from litestar.datastructures import State
from litestar.params import JSONBody

from app.api.guards import PERMISSIONS, require_permission, require_user
from app.api.services import Service
from app.database.sessions import DbSession
from app.features.surveys.schemas import (
    AIImportRequest,
    AIImportResponse,
    CreateSurveyRequest,
    SurveyPermissionsResponse,
    SurveyResponse,
    UpdateSurveyRequest,
)
from app.features.surveys.services import surveys as service
from app.features.surveys.services.ai_import import AIImportService
from app.models.schema.types import PathProjectId, PathSurveyId, UserId

ROUTE = "/projects/{project_id:int}"


@get(ROUTE + "/surveys", guards=[require_permission], opt={"permission": PERMISSIONS.survey.view, "resource": "project"})
async def list_surveys(project_id: PathProjectId, core_session: DbSession) -> list[SurveyResponse]:
    return await service.list_surveys(core_session, project_id)


@post(ROUTE + "/surveys", guards=[require_permission], opt={"permission": PERMISSIONS.survey.create, "resource": "project"})
async def create_survey(
    project_id: PathProjectId,
    data: JSONBody[CreateSurveyRequest],
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> SurveyResponse:
    return await service.create_survey(core_session, request.user, project_id, data)


@get(ROUTE + "/surveys/{survey_id:int}", guards=[require_permission], opt={"permission": PERMISSIONS.survey.view})
async def get_survey(project_id: PathProjectId, survey_id: PathSurveyId, core_session: DbSession) -> SurveyResponse:
    return await service.get_survey(core_session, project_id, survey_id)


@get(ROUTE + "/surveys/{survey_id:int}/my-permissions")
async def get_my_permissions(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    request: Request[UserId, dict, State],
    core_session: DbSession,
) -> SurveyPermissionsResponse:
    return await service.get_my_permissions(core_session, request.user, project_id, survey_id)


@patch(ROUTE + "/surveys/{survey_id:int}", guards=[require_permission], opt={"permission": PERMISSIONS.survey.edit})
async def update_survey(
    project_id: PathProjectId,
    survey_id: PathSurveyId,
    data: JSONBody[UpdateSurveyRequest],
    core_session: DbSession,
) -> SurveyResponse:
    return await service.update_survey(core_session, project_id, survey_id, data)


@delete(ROUTE + "/surveys/{survey_id:int}", guards=[require_permission], opt={"permission": PERMISSIONS.survey.delete})
async def delete_survey(project_id: PathProjectId, survey_id: PathSurveyId, core_session: DbSession) -> None:
    await service.delete_survey(core_session, project_id, survey_id)


router = Router(
    path="",
    route_handlers=[list_surveys, create_survey, get_survey, get_my_permissions, update_survey, delete_survey],
    guards=[require_user],
    tags=["Surveys"],
)


@post("/surveys/ai-import", status_code=200)
async def generate(data: JSONBody[AIImportRequest], ai_import_service: Service[AIImportService]) -> AIImportResponse:
    return AIImportResponse(content=await ai_import_service.generate(data.prompt))


ai_import_router = Router(path="", route_handlers=[generate], guards=[require_user], tags=["Survey builder"])
