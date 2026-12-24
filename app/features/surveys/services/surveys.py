"""Survey workflows own their transactions; request state is passed per call."""

from asyncpg import Connection

from app.features.surveys.errors import SurveyNotFoundError
from app.features.surveys.repositories import surveys as repository
from app.features.surveys.schemas import CreateSurveyRequest, SurveyPermissionsResponse, SurveyResponse, UpdateSurveyRequest
from app.helpers import require
from app.models.schema.types import ProjectId, SurveyId, UserId


async def list_surveys(conn: Connection, project_id: ProjectId) -> list[SurveyResponse]:
    return await repository.list_surveys(conn, project_id)


async def create_survey(conn: Connection, user_id: UserId, project_id: ProjectId, data: CreateSurveyRequest) -> SurveyResponse:
    async with conn.transaction():
        row = await repository.create_survey(conn, user_id, project_id, data)
    return row


async def get_survey(conn: Connection, project_id: ProjectId, survey_id: SurveyId) -> SurveyResponse:
    row = require(await repository.get_survey(conn, project_id, survey_id), SurveyNotFoundError)
    return row


async def get_my_permissions(conn: Connection, user_id: UserId, project_id: ProjectId, survey_id: SurveyId) -> SurveyPermissionsResponse:
    """What the user's project role and survey role together grant on the survey."""
    return SurveyPermissionsResponse(permissions=await repository.get_survey_permissions(conn, user_id, project_id, survey_id))


async def update_survey(conn: Connection, project_id: ProjectId, survey_id: SurveyId, data: UpdateSurveyRequest) -> SurveyResponse:
    async with conn.transaction():
        row = require(await repository.update_survey(conn, project_id, survey_id, data), SurveyNotFoundError)
    return row


async def delete_survey(conn: Connection, project_id: ProjectId, survey_id: SurveyId) -> None:
    """Submission sessions hold the only locators to their encrypted responses,
    so a survey with any is not deleted: its responses are deleted first."""
    async with conn.transaction():
        if not await repository.delete_survey(conn, project_id, survey_id):
            raise SurveyNotFoundError
