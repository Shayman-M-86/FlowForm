"""The compiled answer-definitions claim of submission profile 1.

A published version's definitions are compiled once by the survey publishing compiler (which calls
encode_definitions) and stored beside its content; session start copies the string into the
submission JWT unchanged. The string is canonical unpadded base64url of one
zstd frame holding the positional JSON definitions (definitions.py). See
docs/project-knowledge/backend/implementation/submission-profile-v1.md, "Compiled answer definitions".

Decode only a claim from a verified JWT: publication already validated the
survey and compiled these trusted rules.
"""

from compression import zstd

import msgspec

from app.helpers import decode_base64url, encode_base64url
from app.models.schema.survey_document.definitions import AnswerDefinition

ZSTD_LEVEL = 19

_DECODER = msgspec.json.Decoder(tuple[AnswerDefinition, ...])


def encode_definitions(definitions: tuple[AnswerDefinition, ...]) -> str:
    """Encode the rules compiled from a validated survey."""
    return encode_base64url(zstd.compress(msgspec.json.encode(definitions), level=ZSTD_LEVEL))


def decode_definitions(claim: str) -> tuple[AnswerDefinition, ...]:
    """Reconstruct the typed rules after JWT verification."""
    try:
        raw = zstd.decompress(decode_base64url(claim))
    except zstd.ZstdError as error:
        raise ValueError("answer definitions are not a zstd frame") from error
    return _DECODER.decode(raw)
