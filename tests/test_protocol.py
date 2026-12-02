import pytest

from app.capabilities.encryption.errors import UnknownProtocolVersionError
from app.capabilities.encryption.protocol import CURRENT_PROFILE, PROFILES, get_profile
from app.models.schema.types import ProtocolVersion


def test_profiles_are_keyed_by_their_own_version() -> None:
    assert all(version == profile.version for version, profile in PROFILES.items())
    assert get_profile(CURRENT_PROFILE.version) is CURRENT_PROFILE


def test_unknown_version_is_refused() -> None:
    with pytest.raises(UnknownProtocolVersionError):
        get_profile(ProtocolVersion(999))
