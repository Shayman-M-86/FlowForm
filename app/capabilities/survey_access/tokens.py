"""Survey access tokens. Respondent resolution issues one once it has checked
the link or public survey and planned identity changes; submission start
executes that signed plan in one atomic SQL statement.

A token is an HS256 JWT valid for five minutes and never past the link's own
expiry. ``single_use`` tells start to consume the link once the session is
created. Identity changes and browser recognition commit with that session.
``user_id`` is the account access was granted to, if any: start
refuses the token to any other caller. Access is cached for the token's
lifetime: a link deactivated meanwhile still admits the holder until the token
expires.

The token also carries what start needs from the published version and its
survey key, so start reads neither: the version's compiled answer definitions,
copied unchanged into the submission token, and the key version with the
digest of its public keys. Start looks up the survey ID and key version in the
Rust cache, verifies that digest,
and reads the pinned database row on a miss."""

import time
from datetime import datetime

import msgspec

from app.capabilities.jwt import JWTProfile
from app.capabilities.survey_access.errors import InvalidSurveyAccessError
from app.models.schema.types import (
    ProjectId,
    ResponseStoreId,
    SubjectCode,
    SubjectId,
    SurveyId,
    SurveyKeyVersionId,
    SurveyLinkId,
    SurveyVersionId,
    UserId,
)

RECOGNITION_MAX_AGE = 365 * 24 * 60 * 60


class IdentityPlan(msgspec.Struct, frozen=True, forbid_unknown_fields=True, kw_only=True):
    """Authorised identity changes; resolution plans them without writing.

    Existing subjects must still have their expected ownership at start.
    Merges also move the source's aliases, preserving one-hop histories.
    The new browser credential becomes a cookie only after start commits.
    """

    subject_code: SubjectCode
    subject_user_id: UserId | None
    create: bool = False
    bind: bool = False
    merge: tuple[SubjectId, ...] = ()
    account_subject_id: SubjectId | None = None
    rotate_recognition: bool = False
    revoke_token_hash: str | None = None


class SurveyAccessGrant(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    """The pinned access payload, extended with JWT metadata when signed."""

    project_id: ProjectId
    survey_id: SurveyId
    version_id: SurveyVersionId
    subject_id: SubjectId
    identity: IdentityPlan
    response_store_id: ResponseStoreId
    user_id: UserId | None
    link_id: SurveyLinkId | None
    single_use: bool
    assigned_subject_id: SubjectId | None
    key_version: SurveyKeyVersionId
    # Unpadded base64url SHA-256 of the key version's encoded public keys.
    public_keys_digest: str
    # The version's compiled definitions (app/capabilities/encryption/claims.py), copied unchanged.
    answer_definitions: str


class SurveyAccess(JWTProfile[SurveyAccessGrant]):
    """Issues and verifies access tokens with a key derived from ``secret`` for
    this purpose alone."""

    claims = SurveyAccessGrant
    audience = "flowform:submission-start"
    media_type = "flowform-survey-access+jwt"
    lifetime_seconds = 300
    leeway = 30
    key_context = b"flowform survey access signing v1"
    invalid_error = InvalidSurveyAccessError

    def issue(self, grant: SurveyAccessGrant, not_after: datetime | None) -> tuple[str, int]:
        issued_at = int(time.time())
        expires_at = issued_at + self.lifetime_seconds
        if not_after is not None:
            expires_at = min(expires_at, int(not_after.timestamp()))
        return self.sign(msgspec.to_builtins(grant), expires_at=expires_at), expires_at
