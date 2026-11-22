"""Authorization: subject + resource + permission -> access.

Request flow:

1. ``require_permission`` guard reads the resource IDs from path parameters.
2. ``Authorizer.authorize`` reuses a valid permission token, or asks the
   ``PermissionResolver`` (the database source of truth) and issues a new token.
3. The guard stores ``request.state.permission`` (the ``PermissionSnapshot``)
   and ``request.state.permission_token`` (a replacement token or None).
4. ``attach_permission_token`` adds the replacement token to 2xx responses.
"""

from functools import partial
from typing import Literal, Protocol
from uuid import UUID

from litestar.connection import ASGIConnection
from litestar.datastructures import MutableScopeHeaders
from litestar.exceptions import PermissionDeniedException
from litestar.handlers import BaseRouteHandler
from litestar.types import Guard, Message, Scope

from app.api.security.tokens import PermissionSnapshot, PermissionTokens

PERMISSION_TOKEN_HEADER = "flowform-permission-token"

type Resource = Literal["project", "survey"]


class PermissionResolver(Protocol):
    async def resolve(
        self, subject: str, project_id: UUID, survey_id: UUID | None
    ) -> PermissionSnapshot | None:
        """Return the subject's permissions on exactly this project and survey.

        Must check that the survey belongs to the project. The authorizer
        trusts the returned snapshot without re-checking its subject or resource.
        """
        ...


class Authorizer:
    def __init__(self, tokens: PermissionTokens, resolver: PermissionResolver) -> None:
        self.tokens = tokens
        self.resolver = resolver

    async def authorize(
        self,
        subject: str,
        project_id: UUID,
        survey_id: UUID | None,
        permission: str,
        token: str | None = None,
        *,
        fresh: bool = False,
    ) -> tuple[PermissionSnapshot, str | None]:
        """Return the snapshot and a replacement token, or raise ``PermissionDeniedException``.

        A token that is missing, invalid, or bound to another subject or
        resource falls back to the resolver. ``fresh`` always uses the resolver.
        """
        snapshot = None if fresh else self.tokens.read(token)
        cached = (
            snapshot is not None
            and snapshot.sub == subject
            and snapshot.project_id == project_id
            and snapshot.survey_id == survey_id
        )
        if not cached:
            snapshot = await self.resolver.resolve(subject, project_id, survey_id)
        if snapshot is None or permission not in snapshot.permissions:
            raise PermissionDeniedException()
        replacement = None if cached else self.tokens.issue(snapshot)
        return snapshot, replacement


async def permission_guard(
    connection: ASGIConnection,
    _: BaseRouteHandler,
    *,
    permission: str,
    resource: Resource,
    fresh: bool,
) -> None:
    params = connection.path_params
    authorizer: Authorizer = connection.app.state.authorizer
    snapshot, token = await authorizer.authorize(
        subject=connection.user,
        project_id=params["project_id"],
        survey_id=params["survey_id"] if resource == "survey" else None,
        permission=permission,
        token=connection.headers.get(PERMISSION_TOKEN_HEADER),
        fresh=fresh,
    )
    connection.state.permission = snapshot
    connection.state.permission_token = token


def require_permission(
    permission: str,
    *,
    resource: Resource = "project",
    fresh: bool = False,
) -> Guard:
    """Route guard. Requires ``{project_id:uuid}``, plus ``{survey_id:uuid}`` for surveys."""
    if not permission or resource not in ("project", "survey"):
        raise ValueError("Invalid permission configuration")
    return partial(
        permission_guard, permission=permission, resource=resource, fresh=fresh
    )


async def attach_permission_token(message: Message, scope: Scope) -> None:
    """``before_send`` hook: return replacement tokens on successful responses only."""
    if message["type"] != "http.response.start" or not 200 <= message["status"] < 300:
        return
    token: str | None = scope.get("state", {}).get("permission_token")
    if token is None:
        return
    message.setdefault("headers", [])
    headers = MutableScopeHeaders.from_message(message)
    headers[PERMISSION_TOKEN_HEADER] = token
    headers["cache-control"] = "no-store"
