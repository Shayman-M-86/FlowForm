"""Profile 1 framing and contextual protection. No database or HTTP dependencies."""

from functools import cache
from io import BytesIO
from operator import attrgetter
from uuid import UUID

import cbor2
import msgspec
from cryptography.hazmat.primitives import hpke

from app.capabilities.encryption.keys import HybridPrivateKey, load_public_key
from app.capabilities.encryption.protocol import get_profile
from app.models.schema.shared_models import SubmissionSnapshot
from app.models.schema.survey_document.answers import ClearedAnswer, DateAnswer, MatchingAnswer
from app.models.schema.types import ProtocolVersion


def context(purpose: str, *values: object) -> bytes:
    """Fixed-order deterministic CBOR array; UUIDs are canonical text."""
    return cbor2.dumps([f"flowform:{purpose}", *values], canonical=True)


def suite(protocol: ProtocolVersion) -> hpke.Suite:
    profile = get_profile(protocol)
    return hpke.Suite(profile.hpke_suite.kem, profile.hpke_suite.kdf, profile.hpke_suite.aead)


def key_context(environment: str, survey_id: int, session_id: UUID, key_version: int, protocol: ProtocolVersion, public_key: bytes) -> bytes:
    return context("session-private-key", protocol, environment, survey_id, str(session_id), key_version, public_key)


def locator_context(environment: str, survey_id: int, session_id: UUID, key_version: int, protocol: ProtocolVersion) -> bytes:
    return context("response-locator", protocol, environment, survey_id, str(session_id), key_version)


def protect_locator(locator: bytes, linkage_public_key: bytes, protocol: ProtocolVersion, info: bytes) -> bytes:
    """Seal the locator to PK_link: enc || ciphertext, like the session private key."""
    return suite(protocol).encrypt(locator, load_public_key(linkage_public_key), info=info)


def open_locator(protected: bytes, linkage_private_key: HybridPrivateKey, protocol: ProtocolVersion, info: bytes) -> bytes:
    return suite(protocol).decrypt(protected, linkage_private_key.hpke_private_key(), info=info)


@cache
def _answered_prefix(tag: str) -> bytes:
    """Profile 1 canonical map order is type, state, field_key, answer_value."""
    stream = BytesIO()
    encoder = cbor2.CBOREncoder(stream)
    encoder.encode_length(5, 4)
    for value in ("type", tag, "state", "answered", "field_key"):
        encoder.encode_string(value)
    return stream.getvalue()


_ANSWER_VALUE = cbor2.dumps("answer_value")
_FIELD_KEY = attrgetter("field_key")


def encode_snapshot(snapshot: SubmissionSnapshot) -> bytes:
    """Stream the canonical map without building a second tree of answer dictionaries."""
    stream = BytesIO()
    encoder = cbor2.CBOREncoder(stream, canonical=True)
    encoder.encode_length(5, 1)
    encoder.encode_string("answers")
    encoder.encode_length(4, len(snapshot.answers))
    for answer in sorted(snapshot.answers, key=_FIELD_KEY):
        if isinstance(answer, (ClearedAnswer, DateAnswer, MatchingAnswer)):
            # Preserve the missing value, ISO date and nested pair representations.
            encoder.encode(msgspec.to_builtins(answer))
        else:
            encoder.write(_answered_prefix(answer.__struct_config__.tag))
            encoder.encode_int(answer.field_key)
            encoder.write(_ANSWER_VALUE)
            encoder.encode(answer.answer_value)
    return stream.getvalue()


def encrypt_snapshot(
    snapshot: SubmissionSnapshot, public_key: bytes, protocol: ProtocolVersion, namespace: str, locator: bytes, revision: int
) -> bytes:
    info = context("submission-snapshot", protocol, namespace, locator, revision)
    return suite(protocol).encrypt(encode_snapshot(snapshot), load_public_key(public_key), info=info)


def decrypt_snapshot(
    payload: bytes, private_key: HybridPrivateKey, protocol: ProtocolVersion, namespace: str, locator: bytes, revision: int
) -> SubmissionSnapshot:
    """Authenticate and decode the stored snapshot into its canonical answer models."""
    info = context("submission-snapshot", protocol, namespace, locator, revision)
    plaintext = suite(protocol).decrypt(payload, private_key.hpke_private_key(), info=info)
    return msgspec.convert(cbor2.loads(plaintext), SubmissionSnapshot)
