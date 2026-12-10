"""Factory functions ``create_app`` composes the application from.

Each builds one piece of Litestar configuration worth naming (logging, CORS,
OpenAPI), registers feature services as dependencies, or owns a resource's
lifecycle (the shared HTTP client).
"""

import inspect
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager

import httpx
from litestar import Litestar
from litestar.config.cors import CORSConfig
from litestar.di import Provide
from litestar.logging.config import LoggingConfig
from litestar.openapi import OpenAPIConfig
from litestar.openapi.plugins import ScalarRenderPlugin
from litestar.openapi.spec import Components

from app.api.middleware.authentication import SECURITY_SCHEMES
from app.api.services import FeatureService
from app.core.settings import Settings
from app.integrations.kms import KMS
from app.integrations.structured_logging import ContextFilter, JsonFormatter


def logging_config(settings: Settings) -> LoggingConfig:
    return LoggingConfig(
        filters={"context": {"()": ContextFilter}},
        formatters={"standard": {"()": JsonFormatter}}
        if settings.flowform.logging.log_json
        else {"standard": {"format": "%(levelname)s %(name)s %(message)s"}},
        handlers={
            "queue_listener": {
                "class": "logging.handlers.QueueHandler",
                "queue": {"()": "queue.Queue", "maxsize": -1},
                "listener": "litestar.logging.standard.LoggingQueueListener",
                "handlers": ["console"],
                "filters": ["context"],
            },
            "console": {"class": "logging.StreamHandler", "formatter": "standard"},
        },
        root={"handlers": ["queue_listener"], "level": settings.flowform.logging.level},
        loggers={
            "litestar": {"propagate": True},
            "uvicorn": {"handlers": [], "propagate": True},
            "uvicorn.error": {"handlers": [], "propagate": True},
            "httpx": {"level": "WARNING"},
        },
        # The exception handlers log failures themselves (see app/api/errors.py).
        log_exceptions="never",
    )


def cors_config(settings: Settings) -> CORSConfig | None:
    if not settings.flowform.cors.origins:
        return None
    return CORSConfig(
        allow_origins=settings.flowform.cors.origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "FlowForm-Permission-Token", "X-Request-ID", "traceparent", "tracestate", "baggage"],
        expose_headers=["FlowForm-Permission-Token", "X-Request-ID"],
    )


def openapi_config() -> OpenAPIConfig:
    return OpenAPIConfig(
        title="FlowForm API",
        version="0.1.0",
        # Public operations inherit no bearer requirement; protected operations
        # declare theirs through RouteDocumentation. Also satisfies Redocly.
        security=[],
        render_plugins=[ScalarRenderPlugin()],
        components=Components(security_schemes=SECURITY_SCHEMES),
    )


def provide_services(*services: FeatureService) -> dict[str, Provide]:
    """Provide feature service instances as Litestar dependencies."""
    # flowcheck: ignore[FF-R4-002] deliberate: reads create_app's variable names.
    frame = inspect.currentframe()
    caller_locals = frame.f_back.f_locals if frame is not None and frame.f_back is not None else {}
    del frame  # a frame reference held in a local would form a reference cycle
    for service in services:
        key = service.dependency_key
        if caller_locals.get(key) is not service:
            raise ValueError(f"Hold {type(service).__name__} in a variable named {key} before passing it to provide_services")
    return {service.dependency_key: Provide(_returning(service), sync_to_thread=False) for service in services}


def _returning(instance: object) -> Callable[[], object]:
    # A closure per instance: a lambda with a default argument would expose that
    # argument to Litestar as a parameter to inject.
    return lambda: instance


@asynccontextmanager
async def http_lifespan(app: Litestar, *, http: httpx.AsyncClient) -> AsyncGenerator[None]:
    """Own the shared HTTP client's lifetime: open at startup, close on shutdown.

    Failures propagate and stop startup. Database engines are owned by the
    SQLAlchemy plugin, which runs its own lifespan.
    """
    async with http:
        yield


@asynccontextmanager
async def kms_lifespan(app: Litestar, *, kms: KMS) -> AsyncGenerator[None]:
    async with kms.connected():
        yield
