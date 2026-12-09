"""How a link is read. Its respondent ``url`` is

    {site}/respond/{token}#invitation={jwt}&welcome={welcome}

The path keeps the bearer token that respondent resolution looks up today.
The fragment, which browsers do not send to the server, adds two parts:

- ``welcome``: the survey's title and description, as compact JSON,
  raw-deflated and base64url-encoded, so the browser can render the welcome
  page before any request returns (``DecompressionStream("deflate-raw")``).
- ``invitation``: an HS256 JWT signed by FlowForm naming the link, its survey
  and project, its type and assigned subject, and the SHA-256 of ``welcome``.
  Editing either part breaks the signature.

Every claim is taken from what the link and survey hold, so reading the same
link twice gives the same ``url``. Mutable state (active, expiry, use) is left
to the database, so changing it never invalidates a delivered link; changing
the link's type or subject, or the survey's title or description, yields a new
``url``, and a resolver should refuse an older one whose claims disagree.

A link is read without its url (``read_link``); the url is built only when
asked for (``link_url``)."""

import base64
import hashlib
import hmac
import json
import zlib

import jwt
from pydantic import SecretStr

from app.features.survey_links.schemas import LinkRead, SurveyIntro, WelcomePage
from app.models.orm import SurveyLink

ISSUER = "flowform"
AUDIENCE = "flowform-survey-entry"
PURPOSE = "survey_link"
MEDIA_TYPE = "flowform-survey-link+jwt"
KEY_CONTEXT = b"flowform survey link signing v1"


def encode_binary(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def signing_key(secret: SecretStr) -> bytes:
    """A key derived from ``secret`` for signing survey links alone."""
    return hmac.new(secret.get_secret_value().encode(), KEY_CONTEXT, hashlib.sha256).digest()


def welcome_page(intro: SurveyIntro) -> WelcomePage:
    page = {"title": intro.title}
    if intro.description:
        page["description"] = intro.description
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = compressor.compress(json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode()) + compressor.flush()
    encoded = encode_binary(packed)
    return WelcomePage(encoded=encoded, digest=encode_binary(hashlib.sha256(encoded.encode()).digest()))


def invitation(link: SurveyLink, welcome: WelcomePage, key: bytes) -> str:
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "purpose": PURPOSE,
        "iat": int(link.created_at.timestamp()),
        "link_id": str(link.id),
        "project_id": link.project_id,
        "survey_id": link.survey_id,
        "link_type": link.link_type,
        "subject_id": str(link.assigned_subject_id) if link.assigned_subject_id is not None else None,
        "welcome": welcome.digest,
    }
    return jwt.encode(claims, key, algorithm="HS256", headers={"typ": MEDIA_TYPE})


def link_url(link: SurveyLink, respond_url: str, intro: SurveyIntro, key: bytes) -> str:
    welcome = welcome_page(intro)
    return f"{respond_url}{link.token}#invitation={invitation(link, welcome, key)}&welcome={welcome.encoded}"


def read_link(link: SurveyLink, assigned_subject_email: str | None) -> LinkRead:
    return LinkRead(
        id=link.id,
        name=link.name,
        is_active=link.is_active,
        link_type=link.link_type,
        assignment_source=link.assignment_source,
        assigned_subject_id=link.assigned_subject_id,
        assigned_subject_email=assigned_subject_email,
        expires_at=link.expires_at,
        used_at=link.used_at,
        emailed_at=link.emailed_at,
        created_at=link.created_at,
    )

