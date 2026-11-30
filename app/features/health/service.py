import asyncio
import logging

from opentelemetry.instrumentation.utils import suppress_instrumentation
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.features.health.errors import DatabaseUnavailableError

logger = logging.getLogger(__name__)


async def ping(session: AsyncSession) -> None:
    # Probes run every few seconds: keep their queries out of traces.
    with suppress_instrumentation():
        async with asyncio.timeout(2), session.begin():
            await session.execute(text("SELECT 1"))


async def check_databases(core_session: AsyncSession, response_session: AsyncSession) -> None:
    for name, session in (("core", core_session), ("response", response_session)):
        try:
            await ping(session)
        except (SQLAlchemyError, OSError) as exc:
            logger.warning("Readiness check failed", extra={"database": name})
            raise DatabaseUnavailableError from exc
