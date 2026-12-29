"""Fresh native connections to the disposable PostgreSQL test database."""

import os
from contextlib import asynccontextmanager

import asyncpg


@asynccontextmanager
async def native_connection():
    conn = await asyncpg.connect(os.environ["FLOWFORM_TEST_POSTGRES_URL"].replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        yield conn
    finally:
        await conn.close()
