"""The welcome page sent alongside a signed invitation in the URL fragment."""

import hashlib
import json
import zlib
from dataclasses import dataclass

from app.helpers import encode_base64url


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


def welcome_page(intro: SurveyIntro) -> WelcomePage:
    page = {"title": intro.title}
    if intro.description:
        page["description"] = intro.description
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = compressor.compress(json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode()) + compressor.flush()
    encoded = encode_base64url(packed)
    return WelcomePage(encoded=encoded, digest=encode_base64url(hashlib.sha256(encoded.encode()).digest()))
