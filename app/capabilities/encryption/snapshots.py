"""Profile 1 framing and contextual protection. No database or HTTP dependencies."""

import io
from secrets import token_bytes
from typing import Literal, NotRequired, TypedDict
from uuid import UUID

import cbor2
from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.capabilities.encryption.keys import HybridPrivateKey, load_public_key
from app.capabilities.encryption.protocol import get_profile
from app.models.schema.survey_document.validation.submissions import MAX_SNAPSHOT_BYTES, SubmissionSnapshot
from app.models.schema.types import ProtocolVersion


class StoredAnswer(TypedDict):
    """One answer as the save path stored it: ``Answer.model_dump(mode="json")``."""

    field_uuid: str
    state: Literal["answered", "cleared"]
    answer_value: NotRequired[object]


class StoredSnapshot(TypedDict):
    """A decrypted snapshot exactly as stored, the JSON form of SubmissionSnapshot.

    Reads return it without parsing or validating it again: the save path
    validated it, and authenticated encryption guarantees it is unchanged.
    """

    answers: list[StoredAnswer]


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


def protect_locator(locator: bytes, linkage_key: bytes, info: bytes) -> bytes:
    nonce = token_bytes(12)
    return nonce + AESGCM(linkage_key).encrypt(nonce, locator, info)


def open_locator(protected: bytes, linkage_key: bytes, info: bytes) -> bytes:
    return AESGCM(linkage_key).decrypt(protected[:12], protected[12:], info)


def encode_snapshot(snapshot: SubmissionSnapshot) -> bytes:
    # Sorting makes semantically equal answer collections have the same plaintext.
    payload = {"answers": [answer.model_dump(mode="json") for answer in sorted(snapshot.answers, key=lambda answer: answer.field_uuid.bytes)]}
    encoded = cbor2.dumps(payload, canonical=True)
    if len(encoded) > MAX_SNAPSHOT_BYTES:
        raise ValueError("snapshot exceeds the encoded size limit")
    return encoded


def encrypt_snapshot(
    snapshot: SubmissionSnapshot, public_key: bytes, protocol: ProtocolVersion, namespace: str, locator: bytes, revision: int
) -> bytes:
    info = context("submission-snapshot", protocol, namespace, locator, revision)
    return suite(protocol).encrypt(encode_snapshot(snapshot), load_public_key(public_key), info=info)


def decrypt_snapshot(
    payload: bytes, private_key: HybridPrivateKey, protocol: ProtocolVersion, namespace: str, locator: bytes, revision: int
) -> StoredSnapshot:
    """The stored snapshot as written, after authenticating it; see StoredSnapshot."""
    info = context("submission-snapshot", protocol, namespace, locator, revision)
    plaintext = suite(protocol).decrypt(payload, private_key.hpke_private_key(), info=info)
    if len(plaintext) > MAX_SNAPSHOT_BYTES:
        raise ValueError("stored snapshot exceeds the size limit")
    stream = io.BytesIO(plaintext)
    snapshot: StoredSnapshot = cbor2.CBORDecoder(stream).decode()
    if stream.tell() != len(plaintext):
        raise ValueError("trailing snapshot data")
    return snapshot
