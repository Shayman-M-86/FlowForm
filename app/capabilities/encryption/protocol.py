"""Crypto protocol profiles named by every ``protocol_version`` column.

DRAFT, NOT FINALIZED. Profile 1 was redrafted on 3 December 2026 for the hybrid
post-quantum design (04-encryption-protocol.md). The earlier classical X25519 /
HMAC-addressing draft never produced durable data and no longer exists.

Agreed so far:

- Both asymmetric layers (snapshots to PK_session, SK_session to PK_survey) use
  hybrid HPKE in single-shot base mode: ML-KEM-768 + X25519 (X-Wing) /
  HKDF-SHA256 / AES-256-GCM, through the ``cryptography`` HPKE API. ``enc`` is
  1,120 bytes, the AEAD tag 16, and a public key 1,216 (1,184 + 32).
- Snapshots and SK_session are stored as ``enc || ciphertext``; the response
  locator as ``nonce (12) || ciphertext (32 + 16)`` under K_link. The whole
  context goes in HPKE ``info`` with empty AAD. Plaintext and context are
  deterministic CBOR, with no compression or padding.
- Key representation 1 (keys.py): FlowForm-specific, not standard X-Wing.
  Private keys are the ML-KEM-768 seed (64) followed by the X25519 scalar (32),
  96 bytes; public keys are 1,216 bytes. A protected SK_session is 1,232 bytes.
- Snapshot context, in order: purpose ``flowform:submission-snapshot``,
  protocol version, store namespace, response locator, revision.

Still open (design-decisions.md, "Decisions still needed"): the exact hybrid
draft revision and codepoints, key-protection context bytes, the namespace
representation, CBOR value semantics, the answer vocabulary, size limits and
test vectors. Until those are decided and a profile is marked final here:

- profile 1 may still change, so nothing encrypted under it is durable;
- the integer format numbers below are placeholders, not specifications.

Once a profile is final it is immutable. Any change, however small, needs a new
version, and every version that stored data uses stays here and stays readable.

One numbering covers every table. A survey key row uses the profile's survey key
wrapping; a session row uses its key representation and its session-key and
locator protection; a response row uses its snapshot format. A response row's
version always equals its session's, because the session JWT carries it to the
save endpoint and recovery rejects a mismatch.
"""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from cryptography.hazmat.primitives import hpke

from app.capabilities.encryption.errors import UnknownProtocolVersionError
from app.models.schema.types import ProtocolVersion


@dataclass(frozen=True, slots=True)
class HpkeSuite:
    """An HPKE suite, by the ``cryptography`` identifiers that implement it."""

    kem: hpke.KEM
    kdf: hpke.KDF
    aead: hpke.AEAD


# Hybrid ML-KEM-768 + X25519 (X-Wing), HKDF-SHA256, AES-256-GCM (draft-ietf-hpke-pq).
XWING_HKDF_SHA256_AES_256_GCM: Final = HpkeSuite(
    kem=hpke.KEM.MLKEM768_X25519,
    kdf=hpke.KDF.HKDF_SHA256,
    aead=hpke.AEAD.AES_256_GCM,
)


@dataclass(frozen=True, slots=True)
class ProtocolProfile:
    """Everything needed to produce or read data stored under one protocol_version.

    Each format field names a versioned byte layout owned by the doc section in
    its comment. Those layouts are not yet frozen (see the module docstring).
    """

    version: ProtocolVersion
    # Hybrid HPKE for both asymmetric layers: snapshots sealed to PK_session and
    # SK_session sealed to PK_survey (03-key-hierarchy.md, 04-encryption-protocol.md).
    hpke_suite: HpkeSuite
    # Encodings of complete hybrid public keys (core rows and the JWT) and of
    # complete hybrid private material, for both survey and session keys (03, 04).
    key_representation: int
    # Snapshot plaintext, the authenticated context in HPKE info, and the
    # enc || ciphertext framing stored as encrypted_responses.encrypted_payload (04).
    snapshot_format: int
    # JWT answer-definition and constraint vocabulary, answer states and
    # omission rules (06-submission-authorisation.md, 07-answer-validation.md).
    validation_profile: int
    # SK_session hybrid-HPKE-sealed to PK_survey, enc packed with the ciphertext,
    # and its context (04).
    session_key_protection: int
    # The response locator AES-256-GCM-sealed under K_link, 96-bit nonce packed
    # with the ciphertext, and its context (04, 05-cryptographic-linkage.md).
    locator_protection: int
    # KMS wrapping of SK_survey and K_link and their encryption contexts (03, 04).
    survey_key_wrapping: int


# DRAFT: placeholder format numbers; see the module docstring before relying on it.
PROFILE_1: Final = ProtocolProfile(
    version=ProtocolVersion(1),
    hpke_suite=XWING_HKDF_SHA256_AES_256_GCM,
    key_representation=1,
    snapshot_format=1,
    validation_profile=1,
    session_key_protection=1,
    locator_protection=1,
    survey_key_wrapping=1,
)

PROFILES: Final = MappingProxyType({PROFILE_1.version: PROFILE_1})

# New sessions and survey keys are issued under this profile.
CURRENT_PROFILE: Final = PROFILE_1


def get_profile(version: ProtocolVersion) -> ProtocolProfile:  # flowcheck: ignore[FF-R8-001] scaffold; no encryption code calls it yet
    """Return the profile for a stored or signed version; unknown versions are refused."""
    try:
        return PROFILES[version]
    except KeyError:
        raise UnknownProtocolVersionError(f"protocol_version {version}") from None
