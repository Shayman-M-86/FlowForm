from sqlalchemy import Row, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import SubmissionSession, SurveyKeyVersion, SurveyVersion
from app.models.schema.types import ProjectId, SubmissionSessionId, SurveyId


async def list_sessions(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, offset: int, limit: int) -> list[SubmissionSession]:
    return list(
        (
            await session.scalars(
                select(SubmissionSession)
                .where(SubmissionSession.project_id == project_id, SubmissionSession.survey_id == survey_id)
                .order_by(SubmissionSession.started_at.desc(), SubmissionSession.id)
                .offset(offset)
                .limit(limit)
            )
        ).all()
    )


async def count_sessions(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> int:
    return (
        await session.execute(
            select(func.count())
            .select_from(SubmissionSession)
            .where(SubmissionSession.project_id == project_id, SubmissionSession.survey_id == survey_id)
        )
    ).scalar_one()


async def get_material(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, session_id: SubmissionSessionId) -> Row | None:
    return (
        await session.execute(
            select(SubmissionSession, SurveyKeyVersion, SurveyVersion)
            .join(
                SurveyKeyVersion,
                (SurveyKeyVersion.survey_id == SubmissionSession.survey_id) & (SurveyKeyVersion.version == SubmissionSession.key_version),
            )
            .join(SurveyVersion, (SurveyVersion.survey_id == SubmissionSession.survey_id) & (SurveyVersion.id == SubmissionSession.survey_version_id))
            .where(SubmissionSession.project_id == project_id, SubmissionSession.survey_id == survey_id, SubmissionSession.id == session_id)
        )
    ).one_or_none()
