"""JWT mechanics shared by locally issued credentials; consumers own their authority."""

import hmac
from collections.abc import Mapping
from typing import Any, Literal, cast

import jwt
import msgspec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from jwt.utils import base64url_decode
from pydantic import BaseModel, SecretStr

InvalidToken = jwt.InvalidTokenError
type SigningKey = str | bytes | Ed25519PrivateKey
type Key = SigningKey | Mapping[str, Ed25519PublicKey] | None


class JWTProfile[C: BaseModel | msgspec.Struct]:
    claims: type[C]
    audience: str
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
        claims = payload | {"iss": self.issuer, "aud": self.audience, "exp": expires_at}
        headers = {"typ": self.media_type}
        if kid is not None:
            headers["kid"] = kid
        return jwt.encode(claims, cast(SigningKey, self.key), algorithm=self.algorithm, headers=headers)

    def verify(self, token: str) -> C:
        try:
            key = self.key
            kid = None
            if isinstance(key, Mapping):
                if len(key) == 1:
                    kid, key = next(iter(key.items()))
                else:
                    # Read only the key selector during rotation. PyJWT validates the signed header below.
                    header = msgspec.json.decode(base64url_decode(token.partition(".")[0]), type=dict[str, Any])
                    kid = header["kid"]
                    key = key[kid]
            decoded = jwt.decode_complete(
                token,
                cast(str | bytes | Ed25519PublicKey, key),
                algorithms=[self.algorithm],
                issuer=self.issuer,
                audience=self.audience,
                leeway=self.leeway,
                options={"require": ["exp"]},
            )
            if kid is not None and decoded["header"]["kid"] != kid:
                raise InvalidToken("Unexpected key ID")
            values = decoded["payload"]
            for name in ("iss", "aud", "purpose", "exp", "iat", "nbf"):
                values.pop(name, None)
            if issubclass(self.claims, BaseModel):
                return cast(C, self.claims.model_validate(values))
            return msgspec.convert(values, type=self.claims)
        except (jwt.PyJWTError, ValueError, KeyError, TypeError) as error:
            raise self.invalid_error() from error
