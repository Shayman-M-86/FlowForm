"""Survey workflows own their transactions; request state is passed per call."""

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.surveys.errors import SurveyNotFoundError, SurveyVisibilitySlugError
from app.features.surveys.repositories import surveys as repository
from app.features.surveys.schemas import CreateSurveyRequest, SurveyPermissionsResponse, SurveyResponse, UpdateSurveyRequest
from app.models.orm import Survey
from app.models.schema.types import ProjectId, SurveyId, UserId


def check_visibility_slug(survey: Survey, data: UpdateSurveyRequest) -> None:
    """The survey as the update leaves it is public exactly when it has a slug."""
    changes = data.model_dump(exclude_unset=True)
    visibility = changes.get("visibility", survey.visibility)
    public_slug = changes.get("public_slug", survey.public_slug)
    if (visibility == "public") != (public_slug is not None):
        raise SurveyVisibilitySlugError


def read_survey(row: Row) -> SurveyResponse:
    """A survey read with the number of its published version."""
    survey = row.Survey
    return SurveyResponse(
        id=survey.id,
        project_id=survey.project_id,
        title=survey.title,
        visibility=survey.visibility,
        public_slug=survey.public_slug,
        default_response_store_id=survey.default_response_store_id,
        published_version_number=row.published_version_number,
        created_by_user_id=survey.created_by_user_id,
        created_at=survey.created_at,
        updated_at=survey.updated_at,
    )


async def list_surveys(session: AsyncSession, project_id: ProjectId) -> list[SurveyResponse]:
    return [read_survey(row) for row in await repository.list_surveys(session, project_id)]


async def create_survey(session: AsyncSession, user_id: UserId, project_id: ProjectId, data: CreateSurveyRequest) -> SurveyResponse:
    async with session.begin():
        row = await repository.create_survey(session, user_id, project_id, data)
    return read_survey(row)


async def get_survey(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> SurveyResponse:
    row = await repository.get_survey(session, project_id, survey_id)
    if row is None:
        raise SurveyNotFoundError
    return read_survey(row)


async def get_my_permissions(session: AsyncSession, user_id: UserId, project_id: ProjectId, survey_id: SurveyId) -> SurveyPermissionsResponse:
    """What the user's project role and survey role together grant on the survey."""
    return SurveyPermissionsResponse(permissions=await repository.get_survey_permissions(session, user_id, project_id, survey_id))


async def update_survey(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, data: UpdateSurveyRequest) -> SurveyResponse:
    """The update is written first and the survey it returns is checked, so a
    refused change rolls back with its transaction."""
    async with session.begin():
        row = await repository.update_survey(session, project_id, survey_id, data.model_dump(exclude_unset=True))
        if row is None:
            raise SurveyNotFoundError
        check_visibility_slug(row.Survey, data)
    return read_survey(row)


async def delete_survey(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> None:
    """Submission sessions hold the only locators to their encrypted responses,
    so a survey with any is not deleted: its responses are deleted first."""
    async with session.begin():
        if not await repository.delete_survey(session, project_id, survey_id):
            raise SurveyNotFoundError
