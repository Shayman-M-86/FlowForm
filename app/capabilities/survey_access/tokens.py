"""Survey access tokens. Respondent resolution issues one once it has checked
the link or public survey and established the subject; submission start
verifies it instead of repeating those checks.

A token is an HS256 JWT valid for five minutes and never past the link's own
expiry. ``single_use`` tells start to consume the link once the session is
created. ``user_id`` is the account access was granted to, if any: start
refuses the token to any other caller. Access is cached for the token's
lifetime: a link deactivated meanwhile still admits the holder until the token
expires."""

import time
from datetime import datetime

import msgspec

from app.capabilities.jwt import JWTProfile
from app.capabilities.survey_access.errors import InvalidSurveyAccessError
from app.models.schema.types import ProjectId, SubjectId, SurveyId, SurveyLinkId, SurveyVersionId, UserId


class SurveyAccessGrant(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    """The pinned access payload, extended with JWT metadata when signed."""

    project_id: ProjectId
    survey_id: SurveyId
    version_id: SurveyVersionId
    subject_id: SubjectId
    user_id: UserId | None
    link_id: SurveyLinkId | None
    single_use: bool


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
