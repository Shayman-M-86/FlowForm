"""Independent asymmetric submission credentials. Verification has no signing key."""

import base64
import time
from secrets import token_urlsafe
from typing import Annotated, Literal

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import Field, StrictInt

from app.capabilities.encryption.errors import UnsupportedDefinitionError
from app.core.errors import AuthenticationRequiredError, UnavailableError
from app.models.schema.survey_document.validation.submissions import MAX_FIELDS, MAX_TOKEN_BYTES, Namespace, SubmissionModel
from app.models.schema.survey_document.validation.definitions import AnswerDefinition
from app.models.schema.types import ProtocolVersion

SUBMISSION_MEDIA_TYPE = "flowform-submission+jwt"
PURPOSE = "submission_write"
CLOCK_SKEW = 30
MAX_CREDENTIAL_LIFETIME = 604_800


class InvalidSubmissionCredential(AuthenticationRequiredError):
    detail = "The submission credential is invalid or expired."


class SubmissionUnavailable(UnavailableError):
    detail = "Submission encryption is not configured or is unavailable."


def encode_binary(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def decode_binary(value: str, length: int) -> bytes:
    decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    if len(decoded) != length or encode_binary(decoded) != value:
        raise ValueError("invalid binary claim")
    return decoded


class SubmissionClaims(SubmissionModel):
    iss: str
    aud: str
    iat: StrictInt
    nbf: StrictInt
    exp: StrictInt
    jti: Annotated[str, Field(min_length=20, max_length=64)]
    purpose: Literal["submission_write"]
    protocol_version: Annotated[StrictInt, Field(ge=1, le=32767)]
    session_public_key: Annotated[str, Field(min_length=1622, max_length=1622)]
    response_locator: Annotated[str, Field(min_length=43, max_length=43)]
    store_namespace: Namespace
    answer_definitions: tuple[AnswerDefinition, ...] = Field(max_length=MAX_FIELDS)


class SubmissionHeader(SubmissionModel):
    alg: Literal["EdDSA"]
    typ: Literal["flowform-submission+jwt"]
    kid: Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")]


class SubmissionIssuer:
    def __init__(self, private_pem: str | None, key_id: str, issuer: str, audience: str, lifetime: int) -> None:
        self.private_key: Ed25519PrivateKey | None = None
        if private_pem is not None:
            key = serialization.load_pem_private_key(private_pem.encode(), password=None)
            if not isinstance(key, Ed25519PrivateKey):
                raise ValueError("submission signing key must be Ed25519")
            self.private_key = key
        self.key_id, self.issuer, self.audience, self.lifetime = key_id, issuer, audience, lifetime

    def require_enabled(self) -> Ed25519PrivateKey:
        if self.private_key is None:
            raise SubmissionUnavailable
        return self.private_key

    def issue(
        self, public_key: bytes, locator: bytes, namespace: str, protocol: ProtocolVersion, definitions: tuple[AnswerDefinition, ...], issued_at: int
    ) -> str:
        claims = SubmissionClaims(
            iss=self.issuer,
            aud=self.audience,
            iat=issued_at,
            nbf=issued_at,
            exp=issued_at + self.lifetime,
            jti=token_urlsafe(24),
            purpose=PURPOSE,
            protocol_version=protocol,
            session_public_key=encode_binary(public_key),
            response_locator=encode_binary(locator),
            store_namespace=namespace,
            answer_definitions=definitions,
        )
        token = jwt.encode(
            claims.model_dump(mode="json"), self.require_enabled(), algorithm="EdDSA", headers={"typ": SUBMISSION_MEDIA_TYPE, "kid": self.key_id}
        )
        if len(token) > MAX_TOKEN_BYTES:
            raise UnsupportedDefinitionError("survey definitions exceed the submission token limit")
        return token


class SubmissionVerifier:
    def __init__(self, keys: dict[str, Ed25519PublicKey], issuer: str, audience: str, lifetime: int, namespaces: frozenset[str]) -> None:
        self.keys, self.issuer, self.audience = dict(keys), issuer, audience
        self.lifetime, self.namespaces = lifetime, namespaces

    def verify(self, token: str) -> SubmissionClaims:
        if not self.keys:
            raise SubmissionUnavailable
        try:
            if len(token) > MAX_TOKEN_BYTES:
                raise ValueError("oversized credential")
            header = SubmissionHeader.model_validate(jwt.get_unverified_header(token))
            claims = SubmissionClaims.model_validate(
                jwt.decode(
                    token,
                    self.keys[header.kid],
                    algorithms=["EdDSA"],
                    issuer=self.issuer,
                    audience=self.audience,
                    leeway=CLOCK_SKEW,
                    options={"require": list(SubmissionClaims.model_fields), "strict_aud": True},
                )
            )
            if not 0 < claims.exp - claims.iat <= self.lifetime or claims.nbf != claims.iat or claims.iat > time.time() + CLOCK_SKEW:
                raise ValueError("invalid credential lifetime")
            if claims.protocol_version != 1 or claims.store_namespace not in self.namespaces:
                raise ValueError("unsupported protocol or namespace")
            if len({definition.field_uuid for definition in claims.answer_definitions}) != len(claims.answer_definitions):
                raise ValueError("duplicate definitions")
            decode_binary(claims.session_public_key, 1216)
            decode_binary(claims.response_locator, 32)
            return claims
        except (jwt.PyJWTError, ValueError, KeyError, TypeError) as error:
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
