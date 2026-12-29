"""Litestar wiring for the Rust survey public-key cache shared by API workers."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from flowform_cache import SurveyPublicKeyCache
from litestar import Litestar
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import SkipValidation

from app.core.settings import Settings

KeyCacheHandle = NamedDependency[SkipValidation[SurveyPublicKeyCache]]


class KeyCacheState(State):
    key_cache: SurveyPublicKeyCache


@asynccontextmanager
async def key_cache_lifespan(app: Litestar, *, settings: Settings) -> AsyncGenerator[None]:
    """Attach this worker at startup; Rust detaches its handle on shutdown."""
    config = settings.flowform.cache
    app.state.key_cache = SurveyPublicKeyCache(config.name, config.capacity)
    try:
        yield
    finally:
        del app.state.key_cache


def provide_key_cache(state: KeyCacheState) -> SurveyPublicKeyCache:
    return state.key_cache
