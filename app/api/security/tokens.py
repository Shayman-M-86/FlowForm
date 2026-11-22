"""Signed, short-lived FlowForm permission tokens.

A token is a ``PermissionSnapshot`` serialized as a JWT. This module owns the
cryptography and claim validation only. Whether a snapshot applies to a request
is an authorization decision.
"""

from time import time
from uuid import UUID

import jwt
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

ISSUER = "flowform"
AUDIENCE = "flowform-permissions"
PURPOSE = "resource-permissions"
LIFETIME_SECONDS = 300
MAX_TOKEN_LENGTH = 16_384


class PermissionSnapshot(BaseModel):
    """Effective permissions of one subject on one project or survey."""

    model_config = ConfigDict(frozen=True)

    sub: str = Field(min_length=1)
    user_id: UUID
    project_id: UUID
    survey_id: UUID | None = None
    permissions: frozenset[str]


class PermissionTokens:
    def __init__(self, secret: SecretStr) -> None:
        self._secret = secret.get_secret_value()

    def issue(self, snapshot: PermissionSnapshot) -> str:
        now = int(time())
        return jwt.encode(
            {
                **snapshot.model_dump(mode="json"),
                "iss": ISSUER,
                "aud": AUDIENCE,
                "purpose": PURPOSE,
                "iat": now,
                "exp": now + LIFETIME_SECONDS,
            },
            self._secret,
            algorithm="HS256",
        )

    def read(self, token: str | None) -> PermissionSnapshot | None:
        """Return the verified snapshot, or None for any missing or unusable token."""
        if not token or len(token) > MAX_TOKEN_LENGTH:
            return None
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=["HS256"],
                issuer=ISSUER,
                audience=AUDIENCE,
                options={"require": ["iss", "aud", "purpose", "sub", "iat", "exp"]},
            )
            lifetime = claims["exp"] - claims["iat"]
            if claims["purpose"] != PURPOSE or not 0 < lifetime <= LIFETIME_SECONDS:
                return None
            return PermissionSnapshot.model_validate(claims)
        except jwt.PyJWTError, ValidationError, TypeError:
            return None
