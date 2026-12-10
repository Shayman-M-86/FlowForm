from collections.abc import Collection

import msgspec
from sqlalchemy import Row, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.submissions.schemas import ExportFields
from app.models.orm import SubmissionSession, SurveyKeyVersion, SurveyVersion, document_json
from app.models.schema.survey_document.types import SurveyFieldKey
from app.models.schema.types import ProjectId, SubmissionSessionId, SurveyId, SurveyVersionId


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
) -> list[Row]:
    """Up to 100 sessions after ``after``, each with its key and its version's
    number. Documents are read once per version (``get_export_fields``), not per session."""
    conditions = [SubmissionSession.project_id == project_id, SubmissionSession.survey_id == survey_id]
    if session_ids is not None:
        conditions.append(SubmissionSession.id.in_(session_ids))
    if after is not None:
        conditions.append(SubmissionSession.id > after)
    statement = (
        select(SubmissionSession, SurveyKeyVersion, SurveyVersion.version_number)
        .join(
            SurveyKeyVersion,
            (SurveyKeyVersion.survey_id == SubmissionSession.survey_id) & (SurveyKeyVersion.version == SubmissionSession.key_version),
        )
        .join(SurveyVersion, (SurveyVersion.survey_id == SubmissionSession.survey_id) & (SurveyVersion.id == SubmissionSession.survey_version_id))
        .where(*conditions)
        .order_by(SubmissionSession.id)
        .limit(100)
    )
    return list((await session.execute(statement)).all())


async def get_export_fields(
    session: AsyncSession, survey_id: SurveyId, version_ids: Collection[SurveyVersionId]
) -> dict[SurveyVersionId, ExportFields]:
    """Field keys and readable IDs in document order, read once per version.

    Documents were validated on write. Reading their stored JSON avoids the
    ORM type's reconstruction and validation of the complete authored document.
    """
    rows = await session.execute(
        select(SurveyVersion.id, document_json(SurveyVersion.content).label("content_json")).where(
            SurveyVersion.survey_id == survey_id, SurveyVersion.id.in_(version_ids)
        )
    )
    return {
        row.id: tuple(
            (SurveyFieldKey(block["field"]["key"]), block["field"]["id"])
            for section in msgspec.json.decode(row.content_json)["sections"]
            for block in section["blocks"]
            if block["type"] == "input"
        )
        if row.content_json is not None
        else ()
        for row in rows
    }


async def delete_session(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, session_id: SubmissionSessionId) -> None:
    await session.execute(
        delete(SubmissionSession).where(
            SubmissionSession.project_id == project_id,
            SubmissionSession.survey_id == survey_id,
            SubmissionSession.id == session_id,
        )
    )
