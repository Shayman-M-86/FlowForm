"""Survey invitations. A link's respondent url carries, in its fragment, which
browsers do not send to the server:

- ``welcome``: the survey's title and description, as compact JSON,
  raw-deflated and base64url-encoded, so the browser can render the welcome
  page before any request returns (``DecompressionStream("deflate-raw")``).
- ``invitation``: an HS256 JWT signed by FlowForm naming the link, its survey
  and project, its type and assigned subject, and the SHA-256 of ``welcome``.

Survey links issue invitations; respondent link resolution verifies them and
reads the link by its id. Every claim is taken from what the link and survey
hold, so the same link gives the same invitation. Mutable state (active,
expiry, use) stays in the database, so changing it never invalidates a
delivered link. Changing the link's type or subject gives a new invitation,
and a resolver refuses an older one whose claims disagree with the link."""

import base64
import hashlib
import hmac
import json
import zlib
from dataclasses import dataclass
from typing import Annotated, Literal

import jwt
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictInt, ValidationError

from app.capabilities.survey_invitations.errors import InvalidInvitationError
from app.models.orm import SurveyLink
from app.models.schema.enums import SurveyLinkType
from app.models.schema.types import ProjectId, SubjectId, SurveyId, SurveyLinkId

ISSUER = "flowform"
AUDIENCE = "flowform-survey-entry"
PURPOSE = "survey_link"
MEDIA_TYPE = "flowform-survey-link+jwt"
KEY_CONTEXT = b"flowform survey link signing v1"
MAX_INVITATION_LENGTH = 2048

type InvitationToken = Annotated[
    str, Field(min_length=1, max_length=MAX_INVITATION_LENGTH, pattern=r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
]


@dataclass(frozen=True, slots=True)
class SurveyIntro:
    """What a survey contributes to an invitation: the title and description of
    its published document (the survey's own title before it is published)."""

    title: str
    description: str | None


@dataclass(frozen=True, slots=True)
class WelcomePage:
    """A survey's welcome page as it travels in the url fragment, and the
    digest of it that the invitation signs."""

    encoded: str
    digest: str


class InvitationClaims(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    iss: str
    aud: str
    purpose: Literal["survey_link"]
    iat: StrictInt
    link_id: SurveyLinkId
    project_id: ProjectId
    survey_id: SurveyId
    link_type: SurveyLinkType
    subject_id: SubjectId | None
    welcome: str


def encode_binary(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def welcome_page(intro: SurveyIntro) -> WelcomePage:
    page = {"title": intro.title}
    if intro.description:
        page["description"] = intro.description
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = compressor.compress(json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode()) + compressor.flush()
    encoded = encode_binary(packed)
    return WelcomePage(encoded=encoded, digest=encode_binary(hashlib.sha256(encoded.encode()).digest()))


class SurveyInvitations:
    """Issues and verifies invitations with a key derived from ``secret`` for
    this purpose alone."""

    def __init__(self, secret: SecretStr) -> None:
        self.key = hmac.new(secret.get_secret_value().encode(), KEY_CONTEXT, hashlib.sha256).digest()

    def issue(self, link: SurveyLink, welcome: WelcomePage) -> str:
        claims = InvitationClaims(
            iss=ISSUER,
            aud=AUDIENCE,
            purpose=PURPOSE,
            iat=int(link.created_at.timestamp()),
            link_id=link.id,
            project_id=link.project_id,
            survey_id=link.survey_id,
            link_type=link.link_type,
            subject_id=link.assigned_subject_id,
            welcome=welcome.digest,
        )
        return jwt.encode(claims.model_dump(mode="json"), self.key, algorithm="HS256", headers={"typ": MEDIA_TYPE})

    def verify(self, token: str) -> InvitationClaims:
        """The claims FlowForm signed; ``InvalidInvitationError`` otherwise."""
        try:
            if jwt.get_unverified_header(token).get("typ") != MEDIA_TYPE:
                raise InvalidInvitationError
            return InvitationClaims.model_validate(
                jwt.decode(
                    token,
                    self.key,
                    algorithms=["HS256"],
                    issuer=ISSUER,
                    audience=AUDIENCE,
                    options={"require": [name for name in InvitationClaims.model_fields if name not in {"subject_id"}], "strict_aud": True},
                )
            )
        except (jwt.PyJWTError, ValidationError) as error:
            raise InvalidInvitationError from error
