from collections.abc import Collection

import msgspec
from sqlalchemy import Integer, Row, Select, bindparam, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.submissions.schemas import ExportFields
from app.models.orm import SubmissionSession, SurveyKeyVersion, SurveyVersion, document_json
from app.models.schema.survey_document.types import SurveyFieldKey
from app.models.schema.types import ProjectId, SubmissionSessionId, SurveyId, SurveyVersionId

_LIST_SESSIONS = (
    select(SubmissionSession, SurveyVersion.version_number)
    .join(
        SurveyVersion,
        (SurveyVersion.survey_id == SubmissionSession.survey_id) & (SurveyVersion.id == SubmissionSession.survey_version_id),
    )
    .where(SubmissionSession.project_id == bindparam("project_id"), SubmissionSession.survey_id == bindparam("survey_id"))
    .order_by(SubmissionSession.started_at.desc(), SubmissionSession.id)
    .offset(bindparam("offset", type_=Integer))
    .limit(bindparam("limit", type_=Integer))
)


async def list_sessions(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, offset: int, limit: int) -> list[Row]:
    """Each session with the number of its version."""
    parameters = {"project_id": project_id, "survey_id": survey_id, "offset": offset, "limit": limit}
    return list((await session.execute(_LIST_SESSIONS, parameters)).all())


_COUNT_SESSIONS = (
    select(func.count())
    .select_from(SubmissionSession)
    .where(SubmissionSession.project_id == bindparam("project_id"), SubmissionSession.survey_id == bindparam("survey_id"))
)


async def count_sessions(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId) -> int:
    return (await session.execute(_COUNT_SESSIONS, {"project_id": project_id, "survey_id": survey_id})).scalar_one()


_GET_MATERIAL = (
    select(SubmissionSession, SurveyKeyVersion, SurveyVersion)
    .join(
        SurveyKeyVersion,
        (SurveyKeyVersion.survey_id == SubmissionSession.survey_id) & (SurveyKeyVersion.version == SubmissionSession.key_version),
    )
    .join(SurveyVersion, (SurveyVersion.survey_id == SubmissionSession.survey_id) & (SurveyVersion.id == SubmissionSession.survey_version_id))
    .where(
        SubmissionSession.project_id == bindparam("project_id"),
        SubmissionSession.survey_id == bindparam("survey_id"),
        SubmissionSession.id == bindparam("session_id"),
    )
)
_LOCK_MATERIAL = _GET_MATERIAL.with_for_update(of=SubmissionSession)


async def get_material(
    session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, session_id: SubmissionSessionId, *, lock: bool = False
) -> Row | None:
    statement = _LOCK_MATERIAL if lock else _GET_MATERIAL
    return (await session.execute(statement, {"project_id": project_id, "survey_id": survey_id, "session_id": session_id})).one_or_none()


def export_batch_statement(selected: bool, after: bool) -> Select:
    """The export batch, limited to the selected sessions and to those after a cursor when given."""
    conditions = [SubmissionSession.project_id == bindparam("project_id"), SubmissionSession.survey_id == bindparam("survey_id")]
    if selected:
        conditions.append(SubmissionSession.id.in_(bindparam("session_ids", expanding=True)))
    if after:
        conditions.append(SubmissionSession.id > bindparam("after"))
    return (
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


# One statement per shape, by (selected, after).
_EXPORT_BATCH = {shape: export_batch_statement(*shape) for shape in ((False, False), (False, True), (True, False), (True, True))}


async def export_batch(
    session: AsyncSession,
    project_id: ProjectId,
    survey_id: SurveyId,
    session_ids: list[SubmissionSessionId] | None,
    after: SubmissionSessionId | None,
) -> list[Row]:
    """Up to 100 sessions after ``after``, each with its key and its version's
    number. Documents are read once per version (``get_export_fields``), not per session."""
    statement = _EXPORT_BATCH[session_ids is not None, after is not None]
    parameters = {"project_id": project_id, "survey_id": survey_id, "session_ids": session_ids, "after": after}
    return list((await session.execute(statement, parameters)).all())


_GET_EXPORT_FIELDS = select(SurveyVersion.id, document_json(SurveyVersion.content).label("content_json")).where(
    SurveyVersion.survey_id == bindparam("survey_id"), SurveyVersion.id.in_(bindparam("version_ids", expanding=True))
)


async def get_export_fields(
    session: AsyncSession, survey_id: SurveyId, version_ids: Collection[SurveyVersionId]
) -> dict[SurveyVersionId, ExportFields]:
    """Field keys and readable IDs in document order, read once per version.

    Documents were validated on write. Reading their stored JSON avoids the
    ORM type's reconstruction and validation of the complete authored document.
    """
    rows = await session.execute(_GET_EXPORT_FIELDS, {"survey_id": survey_id, "version_ids": list(version_ids)})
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


_DELETE_SESSION = (
    delete(SubmissionSession)
    .where(
        SubmissionSession.project_id == bindparam("project_id"),
        SubmissionSession.survey_id == bindparam("survey_id"),
        SubmissionSession.id == bindparam("session_id"),
    )
    .execution_options(synchronize_session=False)
)


async def delete_session(session: AsyncSession, project_id: ProjectId, survey_id: SurveyId, session_id: SubmissionSessionId) -> None:
    await session.execute(_DELETE_SESSION, {"project_id": project_id, "survey_id": survey_id, "session_id": session_id})
