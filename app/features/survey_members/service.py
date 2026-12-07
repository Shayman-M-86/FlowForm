"""Survey role assignments. Setting a member's role on a survey assigns it, or
replaces the one the member held there. The survey, member and role must all
belong to the project: the assignment's composite foreign keys check that, and
hold it against concurrent deletes."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.features.survey_members import repository
from app.features.survey_members.errors import SurveyMemberNotFoundError, SurveyNotFoundError
from app.features.survey_members.schemas import SetSurveyRoleRequest, SurveyMemberRead
from app.models.schema.types import MembershipId, ProjectId, SurveyId


async def list_members(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> list[SurveyMemberRead]:
    """Assignments exist only on a survey of the project, so the survey is
    looked up only when it has none."""
    members = await repository.list_assignments(session, project_id, survey_id)
    if not members and not await repository.survey_exists(session, project_id, survey_id):
        raise SurveyNotFoundError
    return members


async def set_role(
    session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId, data: SetSurveyRoleRequest
) -> SurveyMemberRead:
    async with session.begin():
        await repository.set_role(session, project_id, survey_id, membership_id, data.role_id)
        return await repository.get_assignment(session, project_id, survey_id, membership_id)


async def remove_role(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, membership_id: MembershipId) -> None:
    async with session.begin():
        if not await repository.remove_role(session, project_id, survey_id, membership_id):
            raise SurveyMemberNotFoundError
