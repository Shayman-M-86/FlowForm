"""The compiled answer-definitions claim of submission profile 1.

A published version's definitions are compiled once by the survey publishing compiler (which calls
encode_definitions) and stored beside its content; session start copies the string into the
submission JWT unchanged. The string is canonical unpadded base64url of one
zstd frame holding the positional JSON definitions (definitions.py). See
docs/architecture/submission-profile-v1.md, "Compiled answer definitions".

Decode only a claim from a verified JWT: the limits here bound the work, but
the definitions are trusted rules, not input.
"""

from compression import zstd
from typing import Annotated

import msgspec
from msgspec import Meta

from app.helpers import decode_base64url, encode_base64url
from app.models.schema.limits import MAX_DEFINITIONS_BYTES, MAX_DEFINITIONS_CLAIM, MAX_FIELDS
from app.models.schema.survey_document.definitions import AnswerDefinition

ZSTD_LEVEL = 19

_DECODER = msgspec.json.Decoder(Annotated[tuple[AnswerDefinition, ...], Meta(max_length=MAX_FIELDS)])


class DefinitionsTooLargeError(ValueError):
    """The compiled definitions exceed the claim limits."""


def encode_definitions(definitions: tuple[AnswerDefinition, ...]) -> str:
    """The claim for these definitions. Raises DefinitionsTooLargeError."""
    raw = msgspec.json.encode(definitions)
    if len(raw) > MAX_DEFINITIONS_BYTES:
        raise DefinitionsTooLargeError("answer definitions exceed the decompressed limit")
    claim = encode_base64url(zstd.compress(raw, level=ZSTD_LEVEL))
    if len(claim) > MAX_DEFINITIONS_CLAIM:
        raise DefinitionsTooLargeError("answer definitions exceed the claim limit")
    return claim


def decode_definitions(claim: str) -> tuple[AnswerDefinition, ...]:
    """The definitions in a verified claim, whose length SubmissionClaims bounds.
    Raises ValueError for anything but one complete zstd frame within the limit
    or malformed definitions."""
    decompressor = zstd.ZstdDecompressor()
    try:
        raw = decompressor.decompress(decode_base64url(claim), max_length=MAX_DEFINITIONS_BYTES)
    except zstd.ZstdError as error:
        raise ValueError("answer definitions are not a zstd frame") from error
    if not decompressor.eof or decompressor.unused_data:
        raise ValueError("answer definitions are not exactly one complete frame within the limit")
    return _DECODER.decode(raw)
