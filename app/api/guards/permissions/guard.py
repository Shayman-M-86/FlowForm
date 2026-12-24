"""Permission guard: one shared instance, called for every guarded request.

Routes declare what they need through ``opt``::

    @get("/{survey_id:int}", opt={"permission": PERMISSIONS.survey.view})

Everything request-specific comes from Litestar at call time:

- FlowForm user ID: ``connection.user``, from the verified access token's
  user claim, set by ``Auth0AuthenticationMiddleware``. A machine token has
  no user and is refused (403).
- project and survey IDs: ``connection.path_params``
- cached grant: the ``FlowForm-Permission-Token`` header
- required permission: ``handler.opt``. Its name says the resource it
  applies to (``project:edit``, ``survey:view``), so a ``survey:`` permission
  also reads ``survey_id``; ``"resource": "project"`` checks it against the
  project role alone, for routes with no survey in their path.

A guarded route without ``permission`` or ``resource`` fails with a server
error instead of becoming public. ``"fresh": True`` ignores the cached token.

Feature routers register ``require_permission``. It delegates to the shared
``PermissionGuard`` stored in application state during application construction.

On success the guard stores ``request.state.permission`` (the ``Grant``) and
``request.state.permission_token`` (a fresh token, or None when the cached one
was reused).
"""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from asyncpg import Connection
from litestar.connection import ASGIConnection
from litestar.exceptions import PermissionDeniedException
from litestar.handlers import BaseRouteHandler
from opentelemetry import trace
from pydantic import SecretStr

from app.api.guards.permissions import repository, tokens
from app.api.guards.permissions.permission_set import PermissionName
from app.models.schema.types import UserId

AUTHZ = "flowform.authorization"

tracer = trace.get_tracer(__name__)


async def require_permission(connection: ASGIConnection, handler: BaseRouteHandler) -> None:
    permission_guard: PermissionGuard = connection.app.state.permission_guard
    await permission_guard(connection, handler)


class PermissionGuard:
    def __init__(self, secret: SecretStr, acquire: Callable[[], AbstractAsyncContextManager[Connection]]) -> None:
        self.tokens = tokens.PermissionTokens(secret)
        self.acquire = acquire

    def __deepcopy__(self, memo: dict[int, object]) -> PermissionGuard:
        # Litestar deep-copies routers on registration. Stay one shared
        # instance: a copied connection factory would open its own pool.
        return self

    # Denials are expected outcomes, recorded as attributes rather than errors.
    @tracer.start_as_current_span(
        "authorization.check",
        record_exception=False,
        set_status_on_exception=False,
    )
    async def __call__(self, connection: ASGIConnection, handler: BaseRouteHandler) -> None:
        permission: PermissionName = handler.opt["permission"]
        # A permission names its resource: "project:edit", "survey:view". A
        # route without a survey in its path (listing or creating surveys)
        # sets ``"resource": "project"`` to be granted by the project role.
        resource = handler.opt.get("resource") or permission.partition(":")[0]
        # The FlowForm user ID from the access token, set by
        # Auth0AuthenticationMiddleware; None for a machine token.
        user_id: UserId | None = connection.user
        if user_id is None:
            raise PermissionDeniedException()
        project_id = connection.path_params["project_id"]
        survey_id = connection.path_params["survey_id"] if resource == "survey" else None

        span = trace.get_current_span()
        # The kind of resource and the permission name only: no user or
        # resource IDs in trace attributes.
        span.set_attribute(f"{AUTHZ}.resource", resource)
        span.set_attribute(f"{AUTHZ}.permission", permission)

        # 1. Reuse the token if it is valid for this user and resource.
        grant: tokens.Grant | None = None if handler.opt.get("fresh", False) else self.tokens.read(connection.headers.get(tokens.HEADER))
        cached = grant is not None and grant.applies_to(user_id, project_id, survey_id)
        span.set_attribute(f"{AUTHZ}.cache", "hit" if cached else "miss")

        # 2. Otherwise ask the database. A connection is only opened here.
        if not cached:
            async with self.acquire() as conn:
                grant = await repository.get_grant(conn, user_id, project_id, survey_id)

        # 3. Decide.
        if grant is None or permission not in grant.permissions:
            span.set_attribute(f"{AUTHZ}.outcome", "denied")
            raise PermissionDeniedException()
        span.set_attribute(f"{AUTHZ}.outcome", "granted")
        connection.state.permission = grant
        connection.state.permission_token = None if cached else self.tokens.issue(grant)
