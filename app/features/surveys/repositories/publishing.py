"""Publish only the revision that was compiled and replace only the publication that was read."""

import msgspec
from asyncpg import Connection

from app.features.surveys.errors import RevisionConflictError
from app.features.surveys.repositories.versions import VERSION_COLUMNS
from app.features.surveys.schemas import VersionResponse
from app.helpers import require
from app.models.schema.enums import SurveyVersionStatus
from app.models.schema.recovery import NewSurveyKey
from app.models.schema.types import SurveyId, SurveyKeyVersionId, SurveyVersionId


class Publication(msgspec.Struct, frozen=True):
    id: SurveyVersionId
    revision: int
    previous_id: SurveyVersionId | None
    status: SurveyVersionStatus
    content_json: str | None
    has_key: bool
    next_key_version: SurveyKeyVersionId


_GET_PUBLICATION = """
    SELECT v.id, v.revision, s.published_version_id AS previous_id, v.status, NULLIF(v.content::text, 'null') AS content_json,
           EXISTS (SELECT FROM survey_key_versions WHERE survey_id = $1 AND retired_at IS NULL) AS has_key,
           (SELECT coalesce(max(version), 0) + 1 FROM survey_key_versions WHERE survey_id = $1) AS next_key_version
    FROM survey_versions v JOIN surveys s ON s.id = v.survey_id
    WHERE v.survey_id = $1 AND v.version_number = $2 AND v.deleted_at IS NULL
"""


async def get_publication(conn: Connection, survey_id: SurveyId, version_number: int) -> Publication | None:
    row = await conn.fetchrow(_GET_PUBLICATION, survey_id, version_number)
    return None if row is None else Publication(**row)


# Concurrent first publications can generate the same key version.
_INSERT_KEY = """
    INSERT INTO survey_key_versions (survey_id, version, protocol_version, public_key, wrapped_private_key,
        linkage_public_key, wrapped_linkage_private_key, encryption_kms_key_arn, linkage_kms_key_arn)
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) ON CONFLICT DO NOTHING
"""


async def insert_key(conn: Connection, key: NewSurveyKey) -> None:
    await conn.execute(
        _INSERT_KEY,
        key.survey_id,
        key.version,
        key.protocol_version,
        key.public_key,
        key.wrapped_private_key,
        key.linkage_public_key,
        key.wrapped_linkage_private_key,
        key.encryption_kms_key_arn,
        key.linkage_kms_key_arn,
    )


_PUBLISH = (
    """
    WITH switched AS (
        UPDATE surveys SET published_version_id = $2, updated_at = now()
        WHERE id = $1 AND published_version_id IS NOT DISTINCT FROM $3
        RETURNING id
    ), archived AS (
        UPDATE survey_versions SET status = 'archived', updated_at = now()
        WHERE survey_id = (SELECT id FROM switched) AND id = $3 AND status = 'published'
    )
    UPDATE survey_versions
    SET status = 'published', published_at = now(), answer_definitions = $5, updated_at = now()
    WHERE survey_id = (SELECT id FROM switched) AND id = $2 AND revision = $4
      AND status = 'draft' AND deleted_at IS NULL
    RETURNING
"""  # noqa: S608 - fixed RETURNING columns
    + VERSION_COLUMNS
)


async def publish(conn: Connection, survey_id: SurveyId, draft: Publication, definitions: str) -> VersionResponse:
    # A failed revision check must roll back the pointer change and any key insertion.
    row = await conn.fetchrow(_PUBLISH, survey_id, draft.id, draft.previous_id, draft.revision, definitions)
    return VersionResponse(**require(row, RevisionConflictError))


_ARCHIVE = (
    """
    WITH unpublished AS (
        UPDATE surveys SET published_version_id = NULL, updated_at = now()
        WHERE id = $1 AND published_version_id = (
            SELECT id FROM survey_versions WHERE survey_id = $1 AND version_number = $2 AND deleted_at IS NULL
        ) RETURNING id
    )
    UPDATE survey_versions SET status = 'archived', updated_at = now()
    WHERE survey_id = $1 AND version_number = $2 AND deleted_at IS NULL
      AND (status = 'draft' OR (status = 'published' AND EXISTS (SELECT FROM unpublished)))
    RETURNING
"""  # noqa: S608 - fixed RETURNING columns
    + VERSION_COLUMNS
)


async def archive(conn: Connection, survey_id: SurveyId, version_number: int) -> VersionResponse | None:
    row = await conn.fetchrow(_ARCHIVE, survey_id, version_number)
    return None if row is None else VersionResponse(**row)
