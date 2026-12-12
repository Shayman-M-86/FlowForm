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


class IdentityOperation(msgspec.Struct, frozen=True, forbid_unknown_fields=True, kw_only=True, tag_field="action"):
    """What start does to the plan's subject, signed with the caller it was
    planned for: ``user_id`` is the account access was granted to, if any."""


class ReuseSubject(IdentityOperation, frozen=True, tag="reuse"):
    """Use an existing subject; its ownership must still be ``expected_owner``."""

    user_id: UserId | None
    expected_owner: UserId | None


class CreateSubject(IdentityOperation, frozen=True, tag="create"):
    """Insert the subject, owned by the caller's account if any. A restart
    finds the subject already created and reuses it."""

    user_id: UserId | None


class BindSubject(IdentityOperation, frozen=True, tag="bind"):
    """Give an unowned subject to the caller's account. ``transfer_from`` is
    the account's previous subject, which becomes its alias."""

    user_id: UserId
    transfer_from: SubjectId | None = None


class RotateRecognition(msgspec.Struct, frozen=True, forbid_unknown_fields=True, kw_only=True):
    """Issue a new browser credential for the subject, revoking the one presented."""

    revoke_token_hash: str | None = None


class IdentityPlan(msgspec.Struct, frozen=True, forbid_unknown_fields=True, kw_only=True):
    """Authorised identity changes; resolution plans them without writing.

    Existing subjects must still have their expected ownership at start.
    Merges also move the source's aliases, preserving one-hop histories.
    The new browser credential becomes a cookie only after start commits.
    """

    subject_id: SubjectId
    subject_code: SubjectCode
    operation: ReuseSubject | CreateSubject | BindSubject
    # An anonymous browser subject that becomes the subject's alias.
    anonymous_source: SubjectId | None = None
    recognition: RotateRecognition | None = None

    def __post_init__(self) -> None:
        sources = self.merge_sources
        if self.subject_id in sources or len(set(sources)) != len(sources):
            raise ValueError("merge sources must be distinct subjects other than the target")

    @property
    def merge_sources(self) -> tuple[SubjectId, ...]:
        """Subjects that become aliases of this one."""
        transfer = self.operation.transfer_from if isinstance(self.operation, BindSubject) else None
        return tuple(source for source in (transfer, self.anonymous_source) if source is not None)


class SurveyAccessGrant(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    """The pinned access payload, extended with JWT metadata when signed."""

    project_id: ProjectId
    survey_id: SurveyId
    version_id: SurveyVersionId
    identity: IdentityPlan
    response_store_id: ResponseStoreId
    link_id: SurveyLinkId | None
    single_use: bool
    assigned_subject_id: SubjectId | None
    key_version: SurveyKeyVersionId
    # Unpadded base64url SHA-256 of the key version's encoded public keys.
    public_keys_digest: str
    # The version's compiled definitions (app/capabilities/encryption/claims.py), copied unchanged.
    answer_definitions: str

    @property
    def user_id(self) -> UserId | None:
        return self.identity.operation.user_id

    @property
    def subject_id(self) -> SubjectId:
        return self.identity.subject_id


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
