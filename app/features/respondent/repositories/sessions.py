"""Core session persistence; no independent transaction ownership."""

from typing import cast

from sqlalchemy import Row, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.capabilities.survey_access.tokens import SurveyAccessGrant
from app.models.orm import ProjectSubject, ResponseStore, SubmissionSession, Survey, SurveyKeyVersion, SurveyVersion
from app.models.orm.survey_link import SurveyLink
from app.models.schema.types import SubjectCode, SubmissionSessionId, SurveyLinkId, Timestamp


async def get_start_context(
    session: AsyncSession, access: SurveyAccessGrant
) -> Row[str | None, ResponseStore | None, SurveyKeyVersion | None, SubjectCode] | None:
    """Fetch current session dependencies; the verified grant establishes ownership.

    Missing/deleted versions or subjects prevent a start. Store availability and
    the active key are current state, while project/survey/subject/version ids
    remain those resolution signed. No document or identity is resolved again.
    """
    row = (
        await session.execute(
            select(SurveyVersion.answer_definitions, ResponseStore, SurveyKeyVersion, ProjectSubject.subject_code)
            .select_from(Survey)
            .join(SurveyVersion, SurveyVersion.id == access.version_id)
            .join(ProjectSubject, ProjectSubject.id == access.subject_id)
            .outerjoin(ResponseStore, (ResponseStore.id == Survey.default_response_store_id) & ResponseStore.is_active.is_(True))
            .outerjoin(SurveyKeyVersion, (SurveyKeyVersion.survey_id == Survey.id) & SurveyKeyVersion.retired_at.is_(None))
            .where(Survey.id == access.survey_id, SurveyVersion.deleted_at.is_(None))
        )
    ).one_or_none()
    # SQLAlchemy's result types do not mark outer-joined entities as nullable.
    return cast("Row[str | None, ResponseStore | None, SurveyKeyVersion | None, SubjectCode] | None", row)


async def create_session(session: AsyncSession, record: SubmissionSession) -> None:
    session.add(record)
    await session.flush()


async def consume_link(session: AsyncSession, link_id: SurveyLinkId) -> SurveyLinkId | None:
    """Claim a single-use link. None when it was already used. A concurrent
    claim waits for this row and then finds used_at set."""
    return await session.scalar(
        update(SurveyLink).where(SurveyLink.id == link_id, SurveyLink.used_at.is_(None)).values(used_at=func.now()).returning(SurveyLink.id)
    )


async def lock_completion(session: AsyncSession, token_hash: str) -> Row | None:
    """The session the completion credential names, locked, with its survey key."""
    return (
        await session.execute(
            select(SubmissionSession, SurveyKeyVersion)
            .join(
                SurveyKeyVersion,
                (SurveyKeyVersion.survey_id == SubmissionSession.survey_id) & (SurveyKeyVersion.version == SubmissionSession.key_version),
            )
            .where(SubmissionSession.completion_token_hash == token_hash)
            .with_for_update(of=SubmissionSession)
        )
    ).one_or_none()


async def mark_completed(session: AsyncSession, session_id: SubmissionSessionId, revision: int, completed_at: Timestamp) -> None:
    await session.execute(
        update(SubmissionSession)
        .where(SubmissionSession.id == session_id)
        .values(session_status="completed", completed_at=completed_at, completion_revision=revision)
    )
