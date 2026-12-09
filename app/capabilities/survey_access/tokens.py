"""Survey access tokens. Respondent resolution issues one once it has checked
the link or public survey and established the subject; submission start
verifies it instead of repeating those checks.

A token is an HS256 JWT valid for five minutes and never past the link's own
expiry. ``single_use`` tells start to consume the link once the session is
created. ``user_id`` is the account access was granted to, if any: start
refuses the token to any other caller. Access is cached for the token's
lifetime: a link deactivated meanwhile still admits the holder until the token
expires."""

import hashlib
import hmac
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Annotated, Literal

import jwt
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, StrictInt, ValidationError

from app.capabilities.survey_access.errors import InvalidSurveyAccessError, SurveyAccessAccountError, SurveyAccessWindowError
from app.models.schema.types import ProjectId, SubjectId, SurveyId, SurveyLinkId, SurveyVersionId, UserId

ISSUER = "flowform"
AUDIENCE = "flowform:submission-start"
PURPOSE = "survey_access"
MEDIA_TYPE = "flowform-survey-access+jwt"
LIFETIME_SECONDS = 300
CLOCK_SKEW = 30
KEY_CONTEXT = b"flowform survey access signing v1"

type AccessToken = Annotated[str, Field(min_length=1, max_length=2048, pattern=r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")]


class SurveyAccessClaims(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    iss: str
    aud: str
    purpose: Literal["survey_access"]
    iat: StrictInt
    exp: StrictInt
    project_id: ProjectId
    survey_id: SurveyId
    version_id: SurveyVersionId
    subject_id: SubjectId
    user_id: UserId | None
    link_id: SurveyLinkId | None
    single_use: StrictBool


@dataclass(frozen=True, slots=True)
class SurveyAccessGrant:
    """The project, survey, version and subject access is granted for; the
    account it is bound to; and the link that granted it, if any."""

    project_id: ProjectId
    survey_id: SurveyId
    version_id: SurveyVersionId
    subject_id: SubjectId
    user_id: UserId | None
    link_id: SurveyLinkId | None
    single_use: bool


@dataclass(frozen=True, slots=True)
class IssuedAccess:
    token: str
    expires_at: int


class SurveyAccess:
    """Issues and verifies access tokens with a key derived from ``secret`` for
    this purpose alone."""

    def __init__(self, secret: SecretStr) -> None:
        self.key = hmac.new(secret.get_secret_value().encode(), KEY_CONTEXT, hashlib.sha256).digest()

    def issue(self, grant: SurveyAccessGrant, not_after: datetime | None) -> IssuedAccess:
        issued_at = int(time.time())
        expires_at = issued_at + LIFETIME_SECONDS
        if not_after is not None:
            expires_at = min(expires_at, int(not_after.timestamp()))
        if expires_at <= issued_at:
            raise SurveyAccessWindowError
        claims = SurveyAccessClaims(iss=ISSUER, aud=AUDIENCE, purpose=PURPOSE, iat=issued_at, exp=expires_at, **asdict(grant))
        token = jwt.encode(claims.model_dump(mode="json"), self.key, algorithm="HS256", headers={"typ": MEDIA_TYPE})
        return IssuedAccess(token=token, expires_at=expires_at)

    def verify(self, token: str, user_id: UserId | None) -> SurveyAccessClaims:
        """The claims FlowForm signed, for this caller. Raises
        ``InvalidSurveyAccessError``, or ``SurveyAccessAccountError`` when the
        token is bound to another account."""
        try:
            if jwt.get_unverified_header(token).get("typ") != MEDIA_TYPE:
                raise InvalidSurveyAccessError
            claims = SurveyAccessClaims.model_validate(
                jwt.decode(
                    token,
                    self.key,
                    algorithms=["HS256"],
                    issuer=ISSUER,
                    audience=AUDIENCE,
                    leeway=CLOCK_SKEW,
                    options={"require": [name for name in SurveyAccessClaims.model_fields if name not in {"user_id", "link_id"}], "strict_aud": True},
                )
            )
        except (jwt.PyJWTError, ValidationError) as error:
            raise InvalidSurveyAccessError from error
        if not 0 < claims.exp - claims.iat <= LIFETIME_SECONDS:
            raise InvalidSurveyAccessError
        if claims.user_id is not None and claims.user_id != user_id:
            raise SurveyAccessAccountError
        return claims
