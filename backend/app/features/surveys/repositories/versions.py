"""Drafts and version reads. The unique version number resolves competing inserts."""

from asyncpg import Connection

from app.core.errors import ConflictError
from app.features.surveys.schemas import VersionDetailResponse, VersionResponse
from app.models.schema.responses import stored_document
from app.models.schema.survey_document import SurveyContent
from app.models.schema.types import SurveyId, UserId

VERSION_COLUMNS = "id, version_number, revision, status, published_at, created_at, updated_at"
_LIVE = " FROM survey_versions WHERE survey_id = $1 AND deleted_at IS NULL"
_LIST_VERSIONS = "SELECT " + VERSION_COLUMNS + _LIVE + " ORDER BY version_number"


async def list_versions(conn: Connection, survey_id: SurveyId) -> list[VersionResponse]:
    return [VersionResponse(**row) for row in await conn.fetch(_LIST_VERSIONS, survey_id)]


_GET_VERSION = "SELECT " + VERSION_COLUMNS + ", NULLIF(content::text, 'null') AS content" + _LIVE + " AND version_number = $2"


async def get_version(conn: Connection, survey_id: SurveyId, version_number: int) -> VersionDetailResponse | None:
    """Copying a draft requires the parsed document."""
    row = await conn.fetchrow(_GET_VERSION, survey_id, version_number)
    if row is None:
        return None
    fields = dict(row)
    content = fields.pop("content")
    return VersionDetailResponse(**fields, content=None if content is None else SurveyContent.model_validate_json(content))


async def get_version_detail(conn: Connection, survey_id: SurveyId, version_number: int) -> VersionDetailResponse | None:
    """A read-only response forwards the stored document without parsing it."""
    row = await conn.fetchrow(_GET_VERSION, survey_id, version_number)
    if row is None:
        return None
    fields = dict(row)
    content = fields.pop("content")
    return VersionDetailResponse(**fields, content=None if content is None else stored_document(content))


_GET_METADATA = "SELECT " + VERSION_COLUMNS + _LIVE + " AND version_number = $2"


async def get_metadata(conn: Connection, survey_id: SurveyId, version_number: int) -> VersionResponse | None:
    row = await conn.fetchrow(_GET_METADATA, survey_id, version_number)
    return None if row is None else VersionResponse(**row)


_CREATE_VERSION = (
    """
    INSERT INTO survey_versions (survey_id, version_number, status, content, revision, created_by_user_id)
    SELECT $1, coalesce(max(version_number), 0) + 1, 'draft', $2::jsonb, $3, $4
    FROM survey_versions WHERE survey_id = $1
    ON CONFLICT (survey_id, version_number) DO NOTHING RETURNING
"""  # noqa: S608 - fixed SQL fragments
    + VERSION_COLUMNS
)


async def create_version(conn: Connection, user_id: UserId, survey_id: SurveyId, content: SurveyContent | None) -> VersionResponse:
    document = content.model_dump_json() if content is not None else None
    # READ COMMITTED gives each retry a new maximum after a competing insert commits.
    for _ in range(8):
        row = await conn.fetchrow(_CREATE_VERSION, survey_id, document, int(content is not None), user_id)
        if row is not None:
            return VersionResponse(**row)
    raise ConflictError


_SAVE_CONTENT = (
    """
    UPDATE survey_versions SET content = $4::jsonb, revision = revision + 1, updated_at = now()
    WHERE survey_id = $1 AND version_number = $2 AND revision = $3
      AND status = 'draft' AND deleted_at IS NULL RETURNING
"""  # noqa: S608 - fixed SQL fragments
    + VERSION_COLUMNS
)


async def save_content(conn: Connection, survey_id: SurveyId, version_number: int, revision: int, content: SurveyContent) -> VersionResponse | None:
    row = await conn.fetchrow(_SAVE_CONTENT, survey_id, version_number, revision, content.model_dump_json())
    return None if row is None else VersionResponse(**row)
