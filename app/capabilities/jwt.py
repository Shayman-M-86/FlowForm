"""JWT mechanics shared by locally issued credentials; consumers own their authority."""

import hmac
from collections.abc import Mapping
from typing import Any, Literal, cast

import jwt
import msgspec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import BaseModel, SecretStr

InvalidToken = jwt.InvalidTokenError
type SigningKey = str | bytes | Ed25519PrivateKey
type Key = SigningKey | Mapping[str, Ed25519PublicKey] | None


class JWTProfile[C: BaseModel | msgspec.Struct]:
    claims: type[C]
    audience: str
    purpose: str
    media_type: str
    issuer = "flowform"
    algorithm: Literal["HS256", "EdDSA"] = "HS256"
    leeway = 0
    invalid_error: type[Exception] = InvalidToken
    key_context = b""

    def __init__(self, key: Key | SecretStr) -> None:
        if isinstance(key, SecretStr):
            secret = key.get_secret_value().encode()
            key = hmac.digest(secret, self.key_context, "sha256") if self.key_context else secret
        self.key = key

    def sign(self, payload: dict[str, Any], *, expires_at: int, kid: str | None = None) -> str:
        claims = payload | {"iss": self.issuer, "aud": self.audience, "purpose": self.purpose, "exp": expires_at}
        headers = {"typ": self.media_type}
        if kid is not None:
            headers["kid"] = kid
        return jwt.encode(claims, cast(SigningKey, self.key), algorithm=self.algorithm, headers=headers)

    def verify(self, token: str) -> C:
        try:
            key = self.key
            header = jwt.get_unverified_header(token)
            if isinstance(key, Mapping):
                key = key[header["kid"]]
            if header.get("typ") != self.media_type:
                raise InvalidToken("invalid token header")
            payload = jwt.decode(
                token,
                cast(str | bytes | Ed25519PublicKey, key),
                algorithms=[self.algorithm],
                issuer=self.issuer,
                audience=self.audience,
                leeway=self.leeway,
                options={"require": ["exp"]},
            )
            if payload.get("purpose") != self.purpose:
                raise InvalidToken("invalid token purpose")
            metadata = {"iss", "aud", "purpose", "exp", "iat", "nbf"}
            values = {name: value for name, value in payload.items() if name not in metadata}
            if issubclass(self.claims, BaseModel):
                return cast(C, self.claims.model_validate(values))
            return msgspec.convert(values, type=self.claims)
        except (jwt.PyJWTError, ValueError, KeyError, TypeError) as error:
            raise self.invalid_error() from error
