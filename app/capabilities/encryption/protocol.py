"""Crypto protocol profiles named by every ``protocol_version`` column.

DRAFT, NOT FINALIZED. Profile 1's suite, raw 32-byte key serialisation and
binary payload layouts are decided (04-encryption-protocol.md, "Profile 1
decisions"): answers and the session private key are ``enc (32) || ciphertext``,
the addressing secret is ``nonce (12) || ciphertext``, the whole context goes in
HPKE ``info`` with empty AAD, and structured values are deterministic CBOR.
Still open: the HPKE library, key-protection context bytes, the namespace
representation, CBOR value semantics, size limits and test vectors. Until those
are decided and a profile is marked final here:

- profile 1 may still change, so nothing encrypted under it is durable;
- the integer format numbers below are placeholders, not specifications.

Once a profile is final it is immutable. Any change, however small, needs a new
version, and every version that stored data uses stays here and stays readable.

One numbering covers every table. A survey key row uses the profile's survey key
wrapping; a session row uses its session-level parts; an answer row uses its
payload format. An answer's version always equals its session's, because the
session JWT carries it to the save endpoint.
"""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from app.capabilities.encryption.errors import UnknownProtocolVersionError
from app.models.schema.types import ProtocolVersion


@dataclass(frozen=True, slots=True)
class HpkeSuite:
    """An RFC 9180 suite, by its registry identifiers."""

    kem_id: int
    kdf_id: int
    aead_id: int


# RFC 9180 section 7: DHKEM(X25519, HKDF-SHA256), HKDF-SHA256, AES-256-GCM.
X25519_HKDF_SHA256_AES_256_GCM: Final = HpkeSuite(kem_id=0x0020, kdf_id=0x0001, aead_id=0x0002)


@dataclass(frozen=True, slots=True)
class ProtocolProfile:
    """Everything needed to produce or read data stored under one protocol_version.

    Each format field names a versioned byte layout owned by the doc section in
    its comment. Those layouts are not yet written down (see the module docstring).
    """

    version: ProtocolVersion
    # Answers HPKE-sealed to PK_session in single-shot base mode (04-encryption-protocol.md).
    hpke_suite: HpkeSuite
    # Plaintext answer payload, answer context encoding, and the enc + ciphertext
    # serialisation stored as encrypted_answers.encrypted_payload (04).
    answer_payload_format: int
    # Signed validation constraint vocabulary (07-answer-validation.md).
    validation_profile: int
    # SK_session HPKE-sealed to PK_survey; enc packed with the ciphertext (04).
    session_key_protection: int
    # K_address AES-256-GCM-sealed under K_link; 96-bit nonce packed with the ciphertext (04).
    addressing_secret_protection: int
    # HMAC-SHA256 locator input layout and domain separation (05-cryptographic-linkage.md).
    addressing_derivation: int
    # KMS wrapping of SK_survey and K_link and their encryption context (03-key-hierarchy.md).
    survey_key_wrapping: int


# DRAFT: placeholder format numbers; see the module docstring before relying on it.
PROFILE_1: Final = ProtocolProfile(
    version=ProtocolVersion(1),
    hpke_suite=X25519_HKDF_SHA256_AES_256_GCM,
    answer_payload_format=1,
    validation_profile=1,
    session_key_protection=1,
    addressing_secret_protection=1,
    addressing_derivation=1,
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
