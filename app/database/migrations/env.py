import asyncio

from alembic import context
from sqlalchemy import Connection, make_url, pool
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.settings import Settings
from app.models.orm import CoreBase, ResponseBase

# BaseSettings reads required fields from the environment at runtime.
settings = Settings()  # pyright: ignore[reportCallIssue]
bind = context.config.config_ini_section
if bind == "core":
    database_url = str(settings.core_database_url.get_secret_value())
    metadata = CoreBase.metadata
elif bind == "response":
    database_url = str(settings.response_database_url.get_secret_value())
    metadata = ResponseBase.metadata
else:
    raise ValueError("Choose a database with -n core or -n response.")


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
    engine = create_async_engine(
        database_url, poolclass=pool.NullPool, hide_parameters=True
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    run_migrations()
else:
    asyncio.run(run_online())
