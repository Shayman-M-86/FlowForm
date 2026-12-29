"""Immutable stored encryption profiles.

Profile 1 is frozen by docs/project-knowledge/backend/implementation/submission-profile-v1.md and
 tests/fixtures/submission_profile_v1.json (8 December 2026). Earlier draft
profile 1 did not produce durable application data. Changes to ciphertext,
contexts, validation or key representation require a new profile number.

The hybrid construction uses cryptography 50.0.2's MLKEM768_X25519 /
HKDF_SHA256 / AES_256_GCM single-shot API at every asymmetric layer: session
private keys and response locators sealed to the survey's two public keys, and
snapshots sealed to the session's.
Survey KMS protection, locator sealing, snapshot CBOR, key representation and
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
    """The suite selected by one immutable protocol version.

    Its complete byte layouts and validation semantics are fixed by the
    profile document and recovery fixtures, not independently configurable.
    """

    version: ProtocolVersion
    # Hybrid HPKE for every asymmetric layer: snapshots sealed to PK_session,
    # SK_session to PK_survey and locators to PK_link (03-key-hierarchy.md,
    # 04-encryption-protocol.md).
    hpke_suite: HpkeSuite


# Frozen format numbers; see submission-profile-v1.md.
PROFILE_1: Final = ProtocolProfile(
    version=ProtocolVersion(1),
    hpke_suite=XWING_HKDF_SHA256_AES_256_GCM,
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
