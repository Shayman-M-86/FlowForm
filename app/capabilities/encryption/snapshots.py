"""Profile 1 framing and contextual protection. No database or HTTP dependencies."""

from uuid import UUID

import cbor2
import msgspec
from cryptography.hazmat.primitives import hpke

from app.capabilities.encryption.keys import HybridPrivateKey, load_public_key
from app.capabilities.encryption.protocol import get_profile
from app.models.schema.shared_models import SubmissionSnapshot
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


def encode_snapshot(snapshot: SubmissionSnapshot) -> bytes:
    # Sorting makes semantically equal answer collections have the same plaintext.
    answers = sorted(snapshot.answers, key=lambda answer: answer.field_key)
    return cbor2.dumps({"answers": msgspec.to_builtins(answers)}, canonical=True)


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
