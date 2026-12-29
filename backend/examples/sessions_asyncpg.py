"""Native respondent session example. The service holds conn.transaction() through each workflow."""

from secrets import token_urlsafe
from uuid import uuid4

import msgspec
from asyncpg import Connection

from app.capabilities.survey_access.tokens import SurveyAccessGrant
from app.database.integrity import constraint_errors
from app.features.respondent.errors import LinkAlreadyUsedError, SubjectChangedError
from app.helpers import require
from app.models.schema.enums import SubmissionSessionStatus
from app.models.schema.types import ProtocolVersion, SubmissionSessionId, SurveyId, SurveyKeyVersionId, SurveyLinkId, Timestamp


class PublicKeys(msgspec.Struct, frozen=True):
    survey_id: SurveyId
    version: SurveyKeyVersionId
    protocol_version: ProtocolVersion
    public_key: bytes
    linkage_public_key: bytes


# A signed grant pins this version even after retirement.
_GET_PUBLIC_KEYS = """
    SELECT survey_id, version, protocol_version, public_key, linkage_public_key
    FROM survey_key_versions WHERE survey_id = $1 AND version = $2
"""


async def get_public_keys(conn: Connection, survey_id: SurveyId, version: SurveyKeyVersionId) -> PublicKeys | None:
    row = await conn.fetchrow(_GET_PUBLIC_KEYS, survey_id, version)
    return None if row is None else PublicKeys(**row)


class NewSession(msgspec.Struct, frozen=True):
    """Only values generated at start. The signed grant supplies all scope IDs."""

    id: SubmissionSessionId
    store_namespace: str
    completion_token_hash: str
    started_at: Timestamp
    expires_at: Timestamp
    protocol_version: ProtocolVersion
    session_public_key: bytes
    protected_private_key: bytes
    protected_response_locator: bytes


# The verified grant authorizes the start. Only the subject code needs a lookup.
# NULL user IDs are distinct, so anonymous starts always create new subjects.
_CREATE_SESSION = """
    WITH created AS (
        INSERT INTO project_subjects (id, project_id, subject_code, user_id)
        SELECT $8, $1, $9, $7 WHERE $6::uuid IS NULL
        ON CONFLICT ON CONSTRAINT uq_project_subjects_project_user
        DO UPDATE SET user_id = excluded.user_id
        RETURNING id, subject_code
    ), subject AS (
        SELECT id, subject_code FROM project_subjects WHERE project_id = $1 AND id = $6
        UNION ALL
        SELECT id, subject_code FROM created
    ), started AS (
        INSERT INTO submission_sessions (
            project_id, survey_id, survey_version_id, response_store_id, link_id,
            project_subject_id, key_version, id, store_namespace, completion_token_hash,
            started_at, expires_at, protocol_version, session_public_key,
            protected_private_key, protected_response_locator
        )
        SELECT $1, $2, $3, $4, $5, id, $10, $11, $12, $13, $14, $15, $16, $17, $18, $19
        FROM subject
    )
    SELECT subject_code FROM subject
"""


async def create_session(conn: Connection, access: SurveyAccessGrant, record: NewSession) -> str:
    code = await conn.fetchval(
        _CREATE_SESSION,
        access.project_id,
        access.survey_id,
        access.version_id,
        access.response_store_id,
        access.link_id,
        access.assigned_subject_id,
        access.user_id,
        uuid4(),
        token_urlsafe(12),
        access.key_version,
        record.id,
        record.store_namespace,
        record.completion_token_hash,
        record.started_at,
        record.expires_at,
        record.protocol_version,
        record.session_public_key,
        record.protected_private_key,
        record.protected_response_locator,
    )
    return require(code, SubjectChangedError)


class Completion(msgspec.Struct, frozen=True):
    """The fields needed for idempotency, locator recovery and completion."""

    id: SubmissionSessionId
    link_id: SurveyLinkId | None
    session_status: SubmissionSessionStatus
    completion_revision: int | None
    completed_at: Timestamp | None
    started_at: Timestamp
    expires_at: Timestamp
    store_namespace: str
    survey_id: SurveyId
    key_version: SurveyKeyVersionId
    protocol_version: ProtocolVersion
    protected_response_locator: bytes
    key_protocol_version: ProtocolVersion
    linkage_kms_key_arn: str
    wrapped_linkage_private_key: bytes


_LOCK_COMPLETION = """
    SELECT s.id, s.link_id, s.session_status, s.completion_revision, s.completed_at,
           s.started_at, s.expires_at, s.store_namespace, s.survey_id, s.key_version,
           s.protocol_version, s.protected_response_locator, k.protocol_version AS key_protocol_version,
           k.linkage_kms_key_arn, k.wrapped_linkage_private_key
    FROM submission_sessions s
    JOIN survey_key_versions k ON k.survey_id = s.survey_id AND k.version = s.key_version
    WHERE s.completion_token_hash = $1
    FOR UPDATE OF s
"""


async def lock_completion(conn: Connection, token_hash: str) -> Completion | None:
    row = await conn.fetchrow(_LOCK_COMPLETION, token_hash)
    return None if row is None else Completion(**row)


_COMPLETE_LINK = "UPDATE survey_links SET completion_count = completion_count + 1 WHERE id = $1"
_COMPLETE_SESSION = """
    UPDATE submission_sessions SET session_status = 'completed', completed_at = $2, completion_revision = $3
    WHERE id = $1
"""


async def mark_completed(conn: Connection, record: Completion, revision: int, completed_at: Timestamp) -> None:
    if record.link_id is not None:
        with constraint_errors({"ck_survey_links_completions": LinkAlreadyUsedError}):
            await conn.execute(_COMPLETE_LINK, record.link_id)
    await conn.execute(_COMPLETE_SESSION, record.id, completed_at, revision)
