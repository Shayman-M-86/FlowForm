"""Immutable stored encryption profiles.

Profile 1 is frozen by docs/architecture/submission-profile-v1.md and
 tests/fixtures/submission_profile_v1.json (8 December 2026). Earlier draft
profile 1 did not produce durable application data. Changes to ciphertext,
contexts, validation or key representation require a new profile number.

The hybrid construction uses cryptography 50.0.2's MLKEM768_X25519 /
HKDF_SHA256 / AES_256_GCM single-shot API at both asymmetric layers.
Survey KMS protection, locator AEAD, snapshot CBOR, key representation and
validation contracts are all part of that profile. Keep old decoders and
fixtures when adding a new profile; protocol_version never negotiates
arbitrary algorithms from a request.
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

    Each format field names an immutable byte layout documented in the profile.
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


# Frozen format numbers; see submission-profile-v1.md.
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


def get_profile(version: ProtocolVersion) -> ProtocolProfile:
    """Return the profile for a stored or signed version; unknown versions are refused."""
    try:
        return PROFILES[version]
    except KeyError:
        raise UnknownProtocolVersionError(f"protocol_version {version}") from None
