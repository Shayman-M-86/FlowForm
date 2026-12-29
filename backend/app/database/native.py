"""Per-worker PostgreSQL pools. Repositories borrow a connection, services own transactions."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from contextvars import ContextVar

import asyncpg
from litestar import Litestar
from litestar.di import NamedDependency
from litestar.params import SkipValidation
from sqlalchemy.engine import make_url

from app.core.settings import Database
from app.database.config import SERVER_SETTINGS, connection_tls

DbConnection = NamedDependency[SkipValidation[asyncpg.Connection]]


# Pool.release runs in a shielded task that inherits the releasing task's context.
_stateless_release = ContextVar("stateless_release", default=False)


class _Connection(asyncpg.Connection):
    def get_reset_query(self) -> str:
        # Keep asyncpg's local cleanup, cancellation handling and rollback of open transactions.
        return "" if _stateless_release.get() else super().get_reset_query()


class NativeDatabase:
    def __init__(self, database: Database) -> None:
        self.database = database
        self.pool: asyncpg.Pool | None = None

    @asynccontextmanager
    async def resources(self) -> AsyncGenerator[None]:
        url = make_url(str(self.database.url.get_secret_value()))
        if url.get_backend_name() == "sqlite":
            # SQLite is used for schema and stubbed route tests only.
            yield
            return
        dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
        async with asyncpg.create_pool(
            dsn, connection_class=_Connection, min_size=0, max_size=15, ssl=connection_tls(self.database), server_settings=SERVER_SETTINGS
        ) as pool:
            self.pool = pool
            try:
                yield
            finally:
                self.pool = None

    @asynccontextmanager
    async def lifespan(self, app: Litestar) -> AsyncGenerator[None]:
        async with self.resources():
            yield

    @asynccontextmanager
    async def acquire(self, *, stateless: bool = False) -> AsyncGenerator[asyncpg.Connection]:
        if self.pool is None:
            raise RuntimeError("Native database access requires an active PostgreSQL pool")
        marker = None
        try:
            async with self.pool.acquire(timeout=30) as conn:
                yield conn
                # Only opt in for fixed DML that cannot change session state.
                if stateless and not conn.is_in_transaction():
                    marker = _stateless_release.set(True)
        finally:
            if marker is not None:
                _stateless_release.reset(marker)

    async def provide(self) -> AsyncGenerator[asyncpg.Connection]:
        async with self.acquire() as conn:
            yield conn
