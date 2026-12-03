"""Hybrid key representation 1: serialise, protect, recover, reconstruct, decrypt."""

import json
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hpke

from app.capabilities.encryption.errors import MalformedKeyMaterialError
from app.capabilities.encryption.keys import (
    PRIVATE_KEY_LENGTH,
    PUBLIC_KEY_LENGTH,
    HybridPrivateKey,
    load_public_key,
)
from app.capabilities.encryption.protocol import PROFILE_1

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "hybrid_key_representation_v1.json").read_text())
SUITE = hpke.Suite(PROFILE_1.hpke_suite.kem, PROFILE_1.hpke_suite.kdf, PROFILE_1.hpke_suite.aead)
# Placeholder contexts: the real key-protection and snapshot context bytes are not frozen yet.
KEY_INFO = b"test:session-key-protection"
SNAPSHOT_INFO = b"test:submission-snapshot"


def fixture_bytes(name: str) -> bytes:
    return bytes.fromhex(FIXTURE[name])


def test_representation_is_both_component_seeds_then_public_components() -> None:
    key = HybridPrivateKey.generate()

    private = key.private_bytes()
    public = key.public_bytes()

    assert len(private) == PRIVATE_KEY_LENGTH == 96
    assert len(public) == PUBLIC_KEY_LENGTH == 1216
    assert private == key.mlkem_key.private_bytes_raw() + key.x25519_key.private_bytes_raw()
    assert public == key.mlkem_key.public_key().public_bytes_raw() + key.x25519_key.public_key().public_bytes_raw()


def test_session_key_survives_protection_and_recovery() -> None:
    """Issuance then recovery, with nothing carried over but the stored bytes."""
    survey = HybridPrivateKey.generate()
    survey_private, survey_public = survey.private_bytes(), survey.public_bytes()
    session = HybridPrivateKey.generate()
    session_public = session.public_bytes()
    # Issuance: protect SK_session to PK_survey; a save encrypts a snapshot to PK_session.
    protected = SUITE.encrypt(session.private_bytes(), load_public_key(survey_public), info=KEY_INFO)
    encrypted_snapshot = SUITE.encrypt(b"snapshot", load_public_key(session_public), info=SNAPSHOT_INFO)
    del survey, session

    # Recovery: rebuild the survey key, open SK_session, rebuild it and decrypt.
    recovered_survey = HybridPrivateKey.from_private_bytes(survey_private)
    recovered_session = HybridPrivateKey.from_private_bytes(SUITE.decrypt(protected, recovered_survey.hpke_private_key(), info=KEY_INFO))

    assert recovered_survey.public_bytes() == survey_public
    assert recovered_session.public_bytes() == session_public
    assert SUITE.decrypt(encrypted_snapshot, recovered_session.hpke_private_key(), info=SNAPSHOT_INFO) == b"snapshot"


def test_stored_fixture_recovers_and_decrypts_historical_ciphertext() -> None:
    """Ciphertext written before this run (by an earlier build) must still open."""
    survey = HybridPrivateKey.from_private_bytes(fixture_bytes("survey_private_key"))
    session_private = SUITE.decrypt(
        fixture_bytes("protected_session_private_key"),
        survey.hpke_private_key(),
        info=fixture_bytes("session_key_protection_info"),
    )
    session = HybridPrivateKey.from_private_bytes(session_private)

    assert survey.public_bytes() == fixture_bytes("survey_public_key")
    assert session.public_bytes() == fixture_bytes("session_public_key")
    assert SUITE.decrypt(
        fixture_bytes("encrypted_snapshot"),
        session.hpke_private_key(),
        info=fixture_bytes("snapshot_info"),
    ) == fixture_bytes("snapshot_plaintext")


def test_another_survey_key_cannot_recover_the_session_key() -> None:
    session = HybridPrivateKey.generate()
    protected = SUITE.encrypt(session.private_bytes(), load_public_key(HybridPrivateKey.generate().public_bytes()), info=KEY_INFO)

    with pytest.raises(InvalidTag):
        SUITE.decrypt(protected, HybridPrivateKey.generate().hpke_private_key(), info=KEY_INFO)


@pytest.mark.parametrize("length", [0, PRIVATE_KEY_LENGTH - 1, PRIVATE_KEY_LENGTH + 1, 32])
def test_wrong_length_private_key_is_refused(length: int) -> None:
    with pytest.raises(MalformedKeyMaterialError):
        HybridPrivateKey.from_private_bytes(bytes(length))


@pytest.mark.parametrize("length", [0, PUBLIC_KEY_LENGTH - 1, PUBLIC_KEY_LENGTH + 1, 1184])
def test_wrong_length_public_key_is_refused(length: int) -> None:
    with pytest.raises(MalformedKeyMaterialError):
        load_public_key(bytes(length))


def test_invalid_mlkem_public_component_is_refused() -> None:
    with pytest.raises(MalformedKeyMaterialError):
        load_public_key(b"\xff" * PUBLIC_KEY_LENGTH)
