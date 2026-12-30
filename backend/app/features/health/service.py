import asyncio
import logging
from time import monotonic

import asyncpg
from opentelemetry.instrumentation.utils import suppress_instrumentation

from app.api.services import FeatureService
from app.database.native import NativeDatabase
from app.features.health.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)


class ReadinessService(FeatureService):
    """Share one bounded probe per worker, including failures during outages."""

    dependency_key = "readiness_service"

    def __init__(self, core: NativeDatabase, response: NativeDatabase) -> None:
        self.databases = (core, response)
        self.lock = asyncio.Lock()
        self.expires = 0.0
        self.ready = False

    async def check(self) -> None:
        async with self.lock:
            if monotonic() >= self.expires:
                self.ready = await self.probe()
                self.expires = monotonic() + 5
            if not self.ready:
                raise DatabaseUnavailableError

    async def probe(self) -> bool:
        try:
            with suppress_instrumentation():
                async with asyncio.timeout(2):
                    await self.ping()
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError) as exc:
            logger.warning("Readiness probe failed (%s)", type(exc).__name__)
            return False
        return True

    async def ping(self) -> None:
        for database in self.databases:
            async with database.acquire(stateless=True) as conn:
                await conn.fetchval("SELECT 1")
