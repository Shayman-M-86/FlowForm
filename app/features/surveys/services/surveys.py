"""Survey workflows own their transactions; request state is passed per call."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.surveys.errors import SurveyNotFoundError, SurveyVisibilitySlugError
from app.features.surveys.repositories import surveys as repository
from app.features.surveys.schemas import CreateSurveyRequest, SurveyPermissions, SurveyRead, UpdateSurveyRequest
from app.models.orm import Survey
from app.models.schema.types import ProjectId, SurveyId, UserId


def check_visibility_slug(survey: Survey, data: UpdateSurveyRequest) -> None:
    """The survey as the update leaves it is public exactly when it has a slug."""
    changes = data.model_dump(exclude_unset=True)
    visibility = changes.get("visibility", survey.visibility)
    public_slug = changes.get("public_slug", survey.public_slug)
    if (visibility == "public") != (public_slug is not None):
        raise SurveyVisibilitySlugError


async def list_surveys(session: AsyncSession, project_id: ProjectId) -> list[SurveyRead]:
    return [SurveyRead.model_validate(survey) for survey in await repository.list_surveys(session, project_id)]


async def create_survey(session: AsyncSession, user_id: UserId, project_id: ProjectId, data: CreateSurveyRequest) -> SurveyRead:
    async with session.begin():
        survey = await repository.create_survey(session, user_id, project_id, data)
    return SurveyRead.model_validate(survey)


async def get_survey(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> SurveyRead:
    survey = await repository.get_survey(session, project_id, survey_id)
    if survey is None:
        raise SurveyNotFoundError
    return SurveyRead.model_validate(survey)


async def get_my_permissions(session: AsyncSession, user_id: UserId, project_id: ProjectId, survey_id: SurveyId) -> SurveyPermissions:
    """What the user's project role and survey role together grant on the survey."""
    return SurveyPermissions(permissions=await repository.get_survey_permissions(session, user_id, project_id, survey_id))


async def update_survey(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, data: UpdateSurveyRequest) -> SurveyRead:
    """The update is written first and the survey it returns is checked, so a
    refused change rolls back with its transaction."""
    async with session.begin():
        survey = await repository.update_survey(session, project_id, survey_id, data.model_dump(exclude_unset=True))
        if survey is None:
            raise SurveyNotFoundError
        check_visibility_slug(survey, data)
    return SurveyRead.model_validate(survey)


async def delete_survey(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> None:
    """Submission sessions hold the only locators to their encrypted responses,
    so a survey with any is not deleted: its responses are deleted first."""
    async with session.begin():
        if not await repository.delete_survey(session, project_id, survey_id):
            raise SurveyNotFoundError
