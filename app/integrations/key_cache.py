"""Host-wide key cache shared by every API worker process.

Each worker opens its own handle at startup onto the same named tmpfs mapping,
so a key set by one worker is readable by the others. Handles are opened in the
lifespan, never in the app factory: a handle must not be inherited across a
fork (gunicorn ``--preload``, multiprocessing), and the package rejects one that
was.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from flowform_cache import SharedKeyCache
from litestar import Litestar
from litestar.datastructures import State

from app.core.settings import Settings


class KeyCacheState(State):
    """Typed view of the app state entries owned by this module.

    Litestar builds this view from the app state for any handler or dependency
    that annotates ``state: KeyCacheState``.
    """

    key_cache: SharedKeyCache


@asynccontextmanager
async def key_cache_lifespan(app: Litestar, *, settings: Settings) -> AsyncGenerator[None]:
    """Open this worker's handle at startup and drop it on shutdown.

    Failures (wrong capacity for an existing mapping, a non-tmpfs or shared
    directory) propagate and stop startup rather than silently disabling caching.
    """
    cache = SharedKeyCache(
        settings.flowform.cache.name,
        settings.flowform.cache.capacity,
        directory=settings.flowform.cache.directory,
    )
    app.state.key_cache = cache
    try:
        yield
    finally:
        # Unmaps this worker's view; the named mapping stays for other workers.
        del app.state.key_cache


def provide_key_cache(state: KeyCacheState) -> SharedKeyCache:
    """Litestar dependency: this worker's handle onto the shared key cache.

    ``get``/``set``/``delete`` are synchronous and non-blocking (a busy slot is a
    miss or ``False``), so they are safe to call directly from async handlers.
    """
    return state.key_cache
