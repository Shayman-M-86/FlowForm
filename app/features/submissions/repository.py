from sqlalchemy import Row, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import SubmissionSession, SurveyKeyVersion, SurveyVersion
from app.models.schema.types import ProjectId, SubmissionSessionId, SurveyId


async def list_sessions(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, offset: int, limit: int) -> list[Row]:
    """Each session with the number of its version."""
    return list(
        (
            await session.execute(
                select(SubmissionSession, SurveyVersion.version_number)
                .join(
                    SurveyVersion,
                    (SurveyVersion.survey_id == SubmissionSession.survey_id) & (SurveyVersion.id == SubmissionSession.survey_version_id),
                )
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


async def get_material(
    session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, session_id: SubmissionSessionId, *, lock: bool = False
) -> Row | None:
    statement = (
        select(SubmissionSession, SurveyKeyVersion, SurveyVersion)
        .join(
            SurveyKeyVersion,
            (SurveyKeyVersion.survey_id == SubmissionSession.survey_id) & (SurveyKeyVersion.version == SubmissionSession.key_version),
        )
        .join(SurveyVersion, (SurveyVersion.survey_id == SubmissionSession.survey_id) & (SurveyVersion.id == SubmissionSession.survey_version_id))
        .where(SubmissionSession.project_id == project_id, SubmissionSession.survey_id == survey_id, SubmissionSession.id == session_id)
    )
    if lock:
        statement = statement.with_for_update(of=SubmissionSession)
    return (await session.execute(statement)).one_or_none()


async def export_batch(
    session: AsyncSession,
    project_id: ProjectId,
    survey_id: SurveyId,
    session_ids: list[SubmissionSessionId] | None,
    after: SubmissionSessionId | None,
) -> list[SubmissionSession]:
    statement = select(SubmissionSession).where(SubmissionSession.project_id == project_id, SubmissionSession.survey_id == survey_id)
    if session_ids is not None:
        statement = statement.where(SubmissionSession.id.in_(session_ids))
    if after is not None:
        statement = statement.where(SubmissionSession.id > after)
    return list(await session.scalars(statement.order_by(SubmissionSession.id).limit(100)))


async def delete_session(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, session_id: SubmissionSessionId) -> None:
    await session.execute(
        delete(SubmissionSession).where(
            SubmissionSession.project_id == project_id,
            SubmissionSession.survey_id == survey_id,
            SubmissionSession.id == session_id,
        )
    )
