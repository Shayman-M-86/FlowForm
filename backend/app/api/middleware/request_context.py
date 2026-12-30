"""Proxy-correlated request IDs and access logs without URLs or query strings."""

import logging
from time import perf_counter
from typing import cast
from uuid import UUID, uuid4

from litestar.exceptions import HTTPException
from litestar.types import ASGIApp, HTTPScope, Message, Receive, Scope, Send

from app.integrations.structured_logging import request_context

logger = logging.getLogger("flowform.http")


async def attach_request_id(message: Message, scope: Scope) -> None:
    if scope["type"] != "http" or message["type"] != "http.response.start":
        return
    identifier = scope.setdefault("state", {}).setdefault("request_id", str(uuid4()))
    message["headers"] = [(key, value) for key, value in message.get("headers", []) if key.lower() != b"x-request-id"]
    message["headers"].append((b"x-request-id", identifier.encode("ascii")))


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        scope = cast(HTTPScope, scope)
        incoming = next((value for key, value in scope["headers"] if key.lower() == b"x-request-id"), b"")
        try:
            identifier = str(UUID(incoming.decode("ascii")))
        except ValueError:
            identifier = str(uuid4())
        scope.setdefault("state", {})["request_id"] = identifier
        context: dict[str, object] = {"request_id": identifier, "method": scope["method"], "path": scope.get("path_template", "<unmatched>")}
        token = request_context.set(context)
        status = 500
        started = perf_counter()

        async def respond(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, respond)
        except HTTPException as error:
            status = error.status_code
            raise
        finally:
            context["path"] = scope.get("path_template", "<unmatched>")
            if not scope["path"].startswith("/api/v1/health/"):
                logger.info("HTTP request", extra={"status": status, "duration_ms": round((perf_counter() - started) * 1000, 3)})
            request_context.reset(token)
