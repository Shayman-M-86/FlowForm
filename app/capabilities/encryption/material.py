"""Generate and protect independent session material before core persistence.

Only public keys are used, so starting a session needs no KMS call and no secret."""

from dataclasses import dataclass
from secrets import token_bytes

from app.capabilities.encryption.keys import HybridPrivateKey, load_public_key
from app.capabilities.encryption.snapshots import key_context, locator_context, protect_locator, suite
from app.models.schema.types import ProtocolVersion, SubmissionSessionId, SurveyId, SurveyKeyVersionId


@dataclass(frozen=True, slots=True)
class SessionMaterial:
    public_key: bytes
    protected_private_key: bytes
    protected_locator: bytes
    locator: bytes


def generate_material(
    environment: str, survey_id: SurveyId, key_version: SurveyKeyVersionId, session_id: SubmissionSessionId, keys: tuple[int, bytes, bytes]
) -> SessionMaterial:
    """Protect session material with the public-key tuple returned by Rust."""
    version, encryption_key, linkage_key = keys
    protocol = ProtocolVersion(version)
    private = HybridPrivateKey.generate()
    public, locator = private.public_bytes(), token_bytes(32)
    protected_private = suite(protocol).encrypt(
        private.private_bytes(),
        load_public_key(encryption_key),
        info=key_context(environment, survey_id, session_id, key_version, protocol, public),
    )
    protected_locator = protect_locator(locator, linkage_key, protocol, locator_context(environment, survey_id, session_id, key_version, protocol))
    return SessionMaterial(public, protected_private, protected_locator, locator)
