"""Short-lived survey access grants for submission start."""

import time
from datetime import datetime

import msgspec

from app.capabilities.jwt import JWTProfile
from app.capabilities.survey_access.errors import InvalidSurveyAccessError
from app.models.schema.types import (
    ProjectId,
    ResponseStoreId,
    SubjectId,
    SurveyId,
    SurveyKeyVersionId,
    SurveyLinkId,
    SurveyVersionId,
    UserId,
)


class SurveyAccessGrant(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    """The pinned access payload, extended with JWT metadata when signed."""

    project_id: ProjectId
    survey_id: SurveyId
    version_id: SurveyVersionId
    user_id: UserId | None
    response_store_id: ResponseStoreId
    link_id: SurveyLinkId | None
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
