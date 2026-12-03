import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.asymmetric import mlkem, x25519

from app.capabilities.encryption.errors import UnknownProtocolVersionError
from app.capabilities.encryption.protocol import CURRENT_PROFILE, PROFILES, get_profile
from app.models.schema.types import ProtocolVersion


def test_profiles_are_keyed_by_their_own_version() -> None:
    assert all(version == profile.version for version, profile in PROFILES.items())
    assert get_profile(CURRENT_PROFILE.version) is CURRENT_PROFILE


def test_unknown_version_is_refused() -> None:
    with pytest.raises(UnknownProtocolVersionError):
        get_profile(ProtocolVersion(999))


def test_current_suite_is_hybrid_and_binds_its_context() -> None:
    """The pinned library provides the suite with the sizes 04-encryption-protocol.md relies on."""
    suite = CURRENT_PROFILE.hpke_suite
    hpke_suite = hpke.Suite(suite.kem, suite.kdf, suite.aead)
    private_key = hpke.MLKEM768X25519PrivateKey(mlkem.MLKEM768PrivateKey.generate(), x25519.X25519PrivateKey.generate())

    payload = hpke_suite.encrypt(b"snapshot", private_key.public_key(), info=b"context")

    assert suite.kem.enc_length() == 1120
    assert len(payload) == 1120 + len(b"snapshot") + 16
    assert hpke_suite.decrypt(payload, private_key, info=b"context") == b"snapshot"
    with pytest.raises(InvalidTag):
        hpke_suite.decrypt(payload, private_key, info=b"changed context")
