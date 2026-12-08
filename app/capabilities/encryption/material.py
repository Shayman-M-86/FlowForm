"""Generate and protect independent session material before core persistence."""

from dataclasses import dataclass
from secrets import token_bytes

from app.capabilities.encryption.keys import HybridPrivateKey, load_public_key
from app.capabilities.encryption.snapshots import key_context, locator_context, protect_locator, suite
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.models.orm import SurveyKeyVersion
from app.models.schema.types import SubmissionSessionId


@dataclass(frozen=True, slots=True)
class SessionMaterial:
    public_key: bytes
    protected_private_key: bytes
    protected_locator: bytes
    locator: bytes


async def generate_material(keys: SurveyKeys, key: SurveyKeyVersion, session_id: SubmissionSessionId) -> SessionMaterial:
    private = HybridPrivateKey.generate()
    public, locator = private.public_bytes(), token_bytes(32)
    protected_private = suite(key.protocol_version).encrypt(
        private.private_bytes(),
        load_public_key(key.public_key),
        info=key_context(keys.environment, key.survey_id, session_id, key.version, key.protocol_version, public),
    )
    linkage = await keys.linkage(key)
    protected_locator = protect_locator(
        locator, linkage, locator_context(keys.environment, key.survey_id, session_id, key.version, key.protocol_version)
    )
    return SessionMaterial(public, protected_private, protected_locator, locator)
