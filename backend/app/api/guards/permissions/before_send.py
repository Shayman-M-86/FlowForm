"""Return fresh permission tokens on successful responses."""

from litestar.datastructures import MutableScopeHeaders
from litestar.types import Message, Scope

from app.api.guards.permissions import tokens


async def attach_permission_token(message: Message, scope: Scope) -> None:
    """``before_send`` hook: return replacement tokens on successful responses only."""
    if message["type"] != "http.response.start" or not 200 <= message["status"] < 300:
        return
    token: str | None = scope.get("state", {}).get("permission_token")
    if token is None:
        return
    message.setdefault("headers", [])
    headers = MutableScopeHeaders.from_message(message)
    headers[tokens.HEADER] = token
    headers["cache-control"] = "no-store"
