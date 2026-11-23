"""Grants and the signed, short-lived tokens that cache them.

A token is a ``Grant`` serialized as an HS256 JWT. This module owns the
cryptography and claim validation only. Whether a grant applies to a request
is the guard's decision.
"""

from time import time

import jwt
import msgspec
from pydantic import SecretStr

from app.api.guards.permissions.permission_set import PermissionName

HEADER = "flowform-permission-token"
ISSUER = "flowform"
AUDIENCE = "flowform-permissions"
PURPOSE = "resource-permissions"
LIFETIME_SECONDS = 300
MAX_TOKEN_LENGTH = 16_384


class Grant(msgspec.Struct, frozen=True, gc=False):
    """One immutable grant, constructed directly from trusted database rows."""

    sub: str
    user_id: int
    project_id: int
    survey_id: int | None
    permissions: frozenset[PermissionName]

    def applies_to(
        self,
        subject: str,
        project_id: int,
        survey_id: int | None,
    ) -> bool:
        return (
            self.sub == subject
            and self.project_id == project_id
            and self.survey_id == survey_id
        )


def issue(grant: Grant, secret: SecretStr) -> str:
    now = int(time())
    return jwt.encode(
        {
            **msgspec.to_builtins(grant),
            "iss": ISSUER,
            "aud": AUDIENCE,
            "purpose": PURPOSE,
            "iat": now,
            "exp": now + LIFETIME_SECONDS,
        },
        secret.get_secret_value(),
        algorithm="HS256",
    )


def read(token: str | None, secret: SecretStr) -> Grant | None:
    """Return the verified grant, or None for any missing or unusable token."""
    if not token or len(token) > MAX_TOKEN_LENGTH:
        return None
    try:
        claims = jwt.decode(
            token,
            secret.get_secret_value(),
            algorithms=["HS256"],
            issuer=ISSUER,
            audience=AUDIENCE,
            options={"require": ["iss", "aud", "purpose", "sub", "iat", "exp"]},
        )
        lifetime = claims["exp"] - claims["iat"]
        if claims["purpose"] != PURPOSE or not 0 < lifetime <= LIFETIME_SECONDS:
            return None
        return msgspec.convert(claims, type=Grant)
    except jwt.PyJWTError, msgspec.ValidationError, KeyError, TypeError, ValueError:
        return None
