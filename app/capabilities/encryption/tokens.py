"""Independent asymmetric submission credentials. Verification has no signing key."""

from secrets import token_urlsafe

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from app.capabilities.encryption.claims import decode_definitions
from app.capabilities.encryption.errors import InvalidSubmissionCredential, SubmissionUnavailable
from app.capabilities.jwt import JWTProfile, Key
from app.helpers import decode_base64url, encode_base64url
from app.models.schema.shared_models import SubmissionModel
from app.models.schema.survey_document.definitions import AnswerDefinition
from app.models.schema.types import ProtocolVersion, ResponseLocator

CLOCK_SKEW = 30


class SubmissionClaims(SubmissionModel):
    jti: str
    protocol_version: ProtocolVersion
    session_public_key: str
    response_locator: str
    store_namespace: str
    # The version's compiled definitions (app/capabilities/encryption/claims.py), copied unchanged.
    answer_definitions: str


class SubmissionJWT(JWTProfile[SubmissionClaims]):
    claims = SubmissionClaims
    media_type = "flowform-submission+jwt"
    algorithm = "EdDSA"
    leeway = CLOCK_SKEW
    invalid_error = InvalidSubmissionCredential

    def __init__(self, key: Key, issuer: str, audience: str) -> None:
        super().__init__(key)
        self.issuer, self.audience = issuer, audience


class SubmissionIssuer:
    def __init__(self, private_pem: str | None, key_id: str, issuer: str, audience: str, lifetime: int) -> None:
        self.private_key: Ed25519PrivateKey | None = None
        if private_pem is not None:
            key = serialization.load_pem_private_key(private_pem.encode(), password=None)
            if not isinstance(key, Ed25519PrivateKey):
                raise ValueError("submission signing key must be Ed25519")
            self.private_key = key
        self.key_id, self.lifetime = key_id, lifetime
        self.profile = SubmissionJWT(self.private_key, issuer, audience)

    def require_enabled(self) -> Ed25519PrivateKey:
        if self.private_key is None:
            raise SubmissionUnavailable
        return self.private_key

    def issue(self, public_key: bytes, locator: bytes, namespace: str, protocol: ProtocolVersion, definitions: str, issued_at: int) -> str:
        """A signed credential carrying ``definitions``, a version's compiled
        answer-definitions claim, unchanged."""
        return self.profile.sign(
            {
                "jti": token_urlsafe(24),
                "protocol_version": protocol,
                "session_public_key": encode_base64url(public_key),
                "response_locator": encode_base64url(locator),
                "store_namespace": namespace,
                "answer_definitions": definitions,
            },
            expires_at=issued_at + self.lifetime,
            kid=self.key_id,
        )


class SubmissionVerifier:
    def __init__(self, keys: dict[str, Ed25519PublicKey], issuer: str, audience: str, namespaces: frozenset[str]) -> None:
        self.keys, self.namespaces = dict(keys), namespaces
        self.profile = SubmissionJWT(self.keys, issuer, audience)

    def verify(self, token: str) -> tuple[ProtocolVersion, str, bytes, ResponseLocator, tuple[AnswerDefinition, ...]]:
        """The protocol, namespace and decoded save inputs from a verified credential."""
        if not self.keys:
            raise SubmissionUnavailable
        try:
            claims = self.profile.verify(token)
            if claims.store_namespace not in self.namespaces:
                raise ValueError("unconfigured response namespace")
            return (
                ProtocolVersion(claims.protocol_version),
                claims.store_namespace,
                decode_base64url(claims.session_public_key),
                ResponseLocator(decode_base64url(claims.response_locator)),
                decode_definitions(claims.answer_definitions),
            )
        except ValueError as error:
            raise InvalidSubmissionCredential from error


def verification_keys(public_pems: dict[str, str], issuer: SubmissionIssuer) -> dict[str, Ed25519PublicKey]:
    keys: dict[str, Ed25519PublicKey] = {}
    for key_id, pem in public_pems.items():
        key = serialization.load_pem_public_key(pem.encode())
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError("submission verification keys must be Ed25519")
        keys[key_id] = key
    if issuer.private_key is not None:
        public = issuer.private_key.public_key()
        configured = keys.get(issuer.key_id)
        if configured is not None and configured.public_bytes_raw() != public.public_bytes_raw():
            raise ValueError("submission signing and verification keys disagree")
        keys[issuer.key_id] = public
    return keys
