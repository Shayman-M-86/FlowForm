import asyncio

from alembic import context
from sqlalchemy import Connection, make_url, pool

from app.core.settings import DatabaseCommandSettings
from app.database.config import database_config
from app.models.orm import CoreBase, ResponseBase

settings = DatabaseCommandSettings()
bind = context.config.config_ini_section
if bind not in {"core", "response"}:
    raise ValueError("Choose a database with -n core or -n response.")
database = settings.database[bind]
database_url = str(database.url.get_secret_value())
metadata = CoreBase.metadata if bind == "core" else ResponseBase.metadata
if make_url(database_url).drivername != "postgresql+asyncpg":
    raise ValueError("Versioned migrations target PostgreSQL; SQLite is a test harness only.")


def run_migrations(connection: Connection | None = None) -> None:
    context.configure(
        connection=connection,
        url=database_url if connection is None else None,
        target_metadata=metadata,
        literal_binds=connection is None,
        render_as_batch=make_url(database_url).get_backend_name() == "sqlite",
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    config = database_config(database, bind)
    config.engine_config.poolclass = pool.NullPool
    async with config.resources(), config.get_engine().connect() as connection:
        await connection.run_sync(run_migrations)


if context.is_offline_mode():
    run_migrations()
else:
    asyncio.run(run_online())
