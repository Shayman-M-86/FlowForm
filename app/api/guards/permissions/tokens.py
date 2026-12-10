"""Grants and the signed, short-lived tokens that cache them.

The profile declares the cache contract; shared JWT mechanics handle signing
and verification. The guard decides whether a grant applies to a request.
"""

from time import time

import msgspec

from app.api.guards.permissions.permission_set import PermissionName
from app.capabilities.jwt import InvalidToken, JWTProfile
from app.models.schema.types import UserId

HEADER = "flowform-permission-token"


class Grant(msgspec.Struct, frozen=True, gc=False):
    """One immutable grant, constructed directly from trusted database rows."""

    user_id: UserId
    project_id: int
    survey_id: int | None
    permissions: frozenset[PermissionName]

    def applies_to(
        self,
        user_id: UserId,
        project_id: int,
        survey_id: int | None,
    ) -> bool:
        return self.user_id == user_id and self.project_id == project_id and self.survey_id == survey_id


class PermissionTokens(JWTProfile[Grant]):
    claims = Grant
    audience = "flowform-permissions"
    purpose = "resource-permissions"
    media_type = "flowform-permissions+jwt"

    def issue(self, grant: Grant) -> str:
        return self.sign(msgspec.to_builtins(grant), expires_at=int(time()) + 300)

    def read(self, token: str | None) -> Grant | None:
        """A missing or invalid token is a cache miss; the guard queries current permissions."""
        if token:
            try:
                return self.verify(token)
            except InvalidToken:
                pass
        return None
