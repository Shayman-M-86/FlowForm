"""One read per resolution. Association writes only if the validated identity still matches."""

import json

import msgspec
from asyncpg import Connection

from app.database.config import PLATFORM_RESPONSE_STORE
from app.features.respondent.schemas import PublicSurvey
from app.models.schema.types import (
    Email,
    ProjectId,
    ProtocolVersion,
    ResponseStoreId,
    Slug,
    SubjectId,
    SurveyId,
    SurveyKeyVersionId,
    SurveyLinkId,
    SurveyTitle,
    SurveyVersionId,
    Timestamp,
    UserId,
)


class Entry(msgspec.Struct, frozen=True):
    project_id: ProjectId
    survey_id: SurveyId
    title: SurveyTitle
    response_store_id: ResponseStoreId | None
    version_id: SurveyVersionId | None
    content_json: str | None
    answer_definitions: str | None
    key_version: SurveyKeyVersionId | None
    protocol_version: ProtocolVersion | None
    public_key: bytes | None
    linkage_public_key: bytes | None


class LinkedEntry(Entry, frozen=True):
    link_id: SurveyLinkId
    assigned_subject_id: SubjectId | None
    assigned_user_id: UserId | None
    require_authentication: bool
    is_active: bool
    expires_at: Timestamp | None
    completion_count: int


class Association(msgspec.Struct, frozen=True):
    project_id: ProjectId
    survey_id: SurveyId
    assigned_subject_id: SubjectId
    assigned_user_id: UserId | None
    require_authentication: bool
    is_active: bool
    expires_at: Timestamp | None
    completion_count: int
    canonical_subject_id: SubjectId | None
    contact_email: Email | None
    email: Email
    email_verified: bool


# Leave missing publication, destination and key distinguishable from a missing
# survey. Send stored JSON verbatim and never load private keys for resolution.
_STORE_REFERENCE = json.dumps(PLATFORM_RESPONSE_STORE)
_ENTRY = """
    SELECT s.project_id, s.id AS survey_id, s.title, r.id AS response_store_id,
           v.id AS version_id, NULLIF(v.content::text, 'null') AS content_json, v.answer_definitions,
           k.version AS key_version, k.protocol_version, k.public_key, k.linkage_public_key
"""
_ENTRY_FROM = """
    FROM surveys s
    LEFT JOIN survey_versions v ON v.id = s.published_version_id AND v.survey_id = s.id
        AND v.status = 'published' AND v.deleted_at IS NULL
    LEFT JOIN response_stores r ON r.id = s.default_response_store_id AND r.project_id = s.project_id
        AND r.is_active AND r.connection_reference = $2::jsonb
    LEFT JOIN survey_key_versions k ON k.survey_id = s.id AND k.retired_at IS NULL
"""
_GET_ENTRY = (
    _ENTRY
    + """
    , l.id AS link_id, l.assigned_subject_id, p.user_id AS assigned_user_id,
      l.require_authentication, l.is_active, l.expires_at, l.completion_count
"""
    + _ENTRY_FROM
    + """
    JOIN survey_links l ON l.survey_id = s.id AND l.project_id = s.project_id
    LEFT JOIN project_subjects p ON p.id = l.assigned_subject_id AND p.project_id = l.project_id
    WHERE l.id = $1
"""
)


async def get_entry(conn: Connection, link_id: SurveyLinkId) -> LinkedEntry | None:
    row = await conn.fetchrow(_GET_ENTRY, link_id, _STORE_REFERENCE)
    return None if row is None else LinkedEntry(**row)


_GET_PUBLIC_ENTRY = _ENTRY + _ENTRY_FROM + " WHERE s.visibility = 'general' AND s.public_slug = $1"


async def get_public_entry(conn: Connection, public_slug: Slug) -> Entry | None:
    row = await conn.fetchrow(_GET_PUBLIC_ENTRY, public_slug, _STORE_REFERENCE)
    return None if row is None else Entry(**row)


_LIST_PUBLIC = """
    SELECT id, title, public_slug FROM surveys
    WHERE visibility = 'general' ORDER BY id OFFSET $1 LIMIT $2
"""


async def list_public(conn: Connection, offset: int, limit: int) -> list[PublicSurvey]:
    return [PublicSurvey(**row) for row in await conn.fetch(_LIST_PUBLIC, offset, limit)]


_COUNT_PUBLIC = "SELECT count(*) FROM surveys WHERE visibility = 'general'"


async def count_public(conn: Connection) -> int:
    return await conn.fetchval(_COUNT_PUBLIC) or 0


_ASSOCIATION = """
    SELECT l.project_id, l.survey_id, l.assigned_subject_id, l.require_authentication,
           l.is_active, l.expires_at, l.completion_count, p.user_id AS assigned_user_id,
           p.canonical_subject_id, p.contact_email, u.email, u.email_verified
    FROM survey_links l
    JOIN project_subjects p ON p.id = l.assigned_subject_id AND p.project_id = l.project_id
    JOIN users u ON u.id = $1
    WHERE l.id = $2 AND l.require_authentication
"""


async def association(conn: Connection, user_id: UserId, link_id: SurveyLinkId) -> Association | None:
    row = await conn.fetchrow(_ASSOCIATION, user_id, link_id)
    return None if row is None else Association(**row)


_ASSOCIATE_ACCOUNT = """
    UPDATE project_subjects p SET user_id = $1
    FROM survey_links l, users u
    WHERE p.id = $2 AND p.canonical_subject_id IS NULL AND p.contact_email = $3
      AND (p.user_id IS NULL OR p.user_id = $1)
      AND l.id = $4 AND l.assigned_subject_id = p.id AND l.project_id = p.project_id
      AND l.require_authentication AND l.is_active AND l.completion_count = 0
      AND (l.expires_at IS NULL OR l.expires_at > statement_timestamp())
      AND u.id = $1 AND u.email_verified AND u.email = $5
    RETURNING p.id
"""


async def associate_account(conn: Connection, user_id: UserId, link_id: SurveyLinkId, association: Association) -> bool:
    return (
        await conn.fetchval(_ASSOCIATE_ACCOUNT, user_id, association.assigned_subject_id, association.contact_email, link_id, association.email)
        is not None
    )
