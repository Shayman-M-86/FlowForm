"""Scoped submission metadata, recovery material and ordered export batches."""

from collections.abc import Collection
from typing import cast

import msgspec
from asyncpg import Connection, Record

from app.features.submissions.schemas import ExportFields, SubmissionSessionSummary
from app.models.schema.enums import SubmissionSessionStatus
from app.models.schema.recovery import SessionMaterial
from app.models.schema.survey_document.types import SurveyFieldKey
from app.models.schema.types import ProjectId, SubmissionSessionId, SurveyId, SurveyVersionId, Timestamp

_LIST_SESSIONS = """
    SELECT s.id, v.version_number, s.project_subject_id AS subject_id, s.link_id, s.session_status AS status,
           s.started_at, s.completed_at, s.completion_revision::text AS completion_revision, s.expires_at
    FROM submission_sessions s
    JOIN survey_versions v ON v.survey_id = s.survey_id AND v.id = s.survey_version_id
    WHERE s.project_id = $1 AND s.survey_id = $2
      AND ($5::text IS NULL OR s.session_status = $5)
    ORDER BY s.started_at DESC, s.id OFFSET $3 LIMIT $4
"""


async def list_sessions(
    conn: Connection, project_id: ProjectId, survey_id: SurveyId, offset: int, limit: int, status: SubmissionSessionStatus | None
) -> list[SubmissionSessionSummary]:
    rows = await conn.fetch(_LIST_SESSIONS, project_id, survey_id, offset, limit, status)
    return [SubmissionSessionSummary(**row) for row in rows]


_COUNT_SESSIONS = """
    SELECT count(*) FILTER (WHERE session_status = 'completed') AS completed,
           count(*) FILTER (WHERE session_status = 'in_progress') AS in_progress,
           count(*) FILTER (WHERE session_status = 'abandoned') AS abandoned,
           max(coalesce(completed_at, started_at)) AS last_activity
    FROM submission_sessions WHERE project_id = $1 AND survey_id = $2
"""


async def count_sessions(conn: Connection, project_id: ProjectId, survey_id: SurveyId) -> tuple[dict[SubmissionSessionStatus, int], Timestamp | None]:
    # An aggregate without GROUP BY returns one row even for an empty survey.
    row = cast(Record, await conn.fetchrow(_COUNT_SESSIONS, project_id, survey_id))
    return {"completed": row["completed"], "in_progress": row["in_progress"], "abandoned": row["abandoned"]}, row["last_activity"]


_MATERIAL = """
    SELECT s.id, s.survey_id, s.survey_version_id, v.version_number, s.project_subject_id, s.link_id,
           s.session_status, s.started_at, s.completed_at, s.completion_revision, s.expires_at,
           s.key_version, s.protocol_version, s.store_namespace, s.protected_response_locator,
           s.session_public_key, s.protected_private_key, k.protocol_version AS key_protocol_version,
           k.linkage_kms_key_arn, k.wrapped_linkage_private_key, k.wrapped_private_key, k.encryption_kms_key_arn
    FROM submission_sessions s
    JOIN survey_key_versions k ON k.survey_id = s.survey_id AND k.version = s.key_version
    JOIN survey_versions v ON v.survey_id = s.survey_id AND v.id = s.survey_version_id
    WHERE s.project_id = $1 AND s.survey_id = $2
"""
_GET_MATERIAL = _MATERIAL + " AND s.id = $3"


async def get_material(conn: Connection, project_id: ProjectId, survey_id: SurveyId, session_id: SubmissionSessionId) -> SessionMaterial | None:
    row = await conn.fetchrow(_GET_MATERIAL, project_id, survey_id, session_id)
    return None if row is None else SessionMaterial(**row)


_BATCH_END = " ORDER BY s.id LIMIT 100"
_EXPORT_ALL = _MATERIAL + _BATCH_END
_EXPORT_AFTER = _MATERIAL + " AND s.id > $3" + _BATCH_END
_SELECTED = _MATERIAL + " AND s.id = ANY($3::uuid[])"
_EXPORT_SELECTED = _SELECTED + _BATCH_END
_EXPORT_SELECTED_AFTER = _SELECTED + " AND s.id > $4" + _BATCH_END


async def export_batch(
    conn: Connection, project_id: ProjectId, survey_id: SurveyId, session_ids: list[SubmissionSessionId] | None, after: SubmissionSessionId | None
) -> list[SessionMaterial]:
    """An empty selection matches nothing. Keep cursor predicates indexable."""
    if session_ids is None:
        if after is None:
            rows = await conn.fetch(_EXPORT_ALL, project_id, survey_id)
        else:
            rows = await conn.fetch(_EXPORT_AFTER, project_id, survey_id, after)
    elif after is None:
        rows = await conn.fetch(_EXPORT_SELECTED, project_id, survey_id, session_ids)
    else:
        rows = await conn.fetch(_EXPORT_SELECTED_AFTER, project_id, survey_id, session_ids, after)
    return [SessionMaterial(**row) for row in rows]


_GET_EXPORT_FIELDS = """
    SELECT id, NULLIF(content::text, 'null') FROM survey_versions
    WHERE survey_id = $1 AND id = ANY($2::bigint[])
"""


async def get_export_fields(conn: Connection, survey_id: SurveyId, version_ids: Collection[SurveyVersionId]) -> dict[SurveyVersionId, ExportFields]:
    """Read each validated document once per version, preserving authored field order."""
    rows = await conn.fetch(_GET_EXPORT_FIELDS, survey_id, list(version_ids))
    return {
        version_id: tuple(
            (SurveyFieldKey(block["field"]["key"]), block["field"]["id"])
            for section in msgspec.json.decode(document)["sections"]
            for block in section["blocks"]
            if block["type"] == "input"
        )
        if document is not None
        else ()
        for version_id, document in rows
    }


_DELETE_SESSION = "DELETE FROM submission_sessions WHERE project_id = $1 AND survey_id = $2 AND id = $3 RETURNING id"


async def delete_session(conn: Connection, project_id: ProjectId, survey_id: SurveyId, session_id: SubmissionSessionId) -> bool:
    return await conn.fetchval(_DELETE_SESSION, project_id, survey_id, session_id) is not None
