"""Driver/pool experiments for the opt-in HTTP benchmark only."""

import asyncio
import importlib
import os
from contextlib import asynccontextmanager
from functools import partial
from statistics import median
from time import perf_counter_ns

import httpx
from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.database.config import database_configs


def single_query_ping(dialect, connection):
    """Experimental asyncpg probe: preserve SQLAlchemy's disconnect handling.

    Execute an actual SELECT in autocommit so the health check does not need
    its own explicit BEGIN/ROLLBACK. Restore write transaction behavior even
    when the probe fails. This is a test-only, dialect-specific experiment.
    """
    before = connection.autocommit
    connection.autocommit = True
    cursor = connection.cursor()
    try:
        cursor.execute("SELECT 1")
    finally:
        cursor.close()
        connection.autocommit = before
    return True


def install_single_query_ping(monkeypatch):
    monkeypatch.setattr(PGDialect_asyncpg, "do_ping", single_query_ping)


def read_only_resolution(original):
    async def resolve(session, user_id, token):
        # Resolution is a single read-only SELECT. Keep start/verify/save on
        # their existing transactional connections and leave health checks on.
        await session.connection(execution_options={"isolation_level": "AUTOCOMMIT"})
        return await original(session, user_id, token)

    return resolve


@asynccontextmanager
async def native_lifespan(app, *, pool, original):
    await pool.open(wait=True)
    try:
        async with original(app):
            yield
    finally:
        await pool.close()


def pool_settings(settings):
    """Retain transactions/timeouts while changing only test engine settings."""
    configs = database_configs(settings)
    pre_ping = os.environ.get("FLOWFORM_LATENCY_POOL_PRE_PING", "1") != "0"
    native = os.environ.get("FLOWFORM_LATENCY_POOL", "sqlalchemy") == "psycopg"
    for config in configs:
        assert config.connection_string is not None
        url = make_url(config.connection_string)
        if os.environ.get("FLOWFORM_LATENCY_DRIVER") == "psycopg":
            # Settings intentionally accepts only the production drivers. Seed
            # and verification keep using asyncpg; only the API engine changes.
            url = url.set(drivername="postgresql+psycopg")
            config.connection_string = url.render_as_string(hide_password=False)
        config.engine_config.pool_pre_ping = pre_ping
        if not native:
            config.engine_config.pool_use_lifo = os.environ.get("FLOWFORM_LATENCY_POOL_LIFO") == "1"
        if not native and "FLOWFORM_LATENCY_POOL_SIZE" in os.environ:
            config.engine_config.pool_size = int(os.environ["FLOWFORM_LATENCY_POOL_SIZE"])
        if not native and "FLOWFORM_LATENCY_MAX_OVERFLOW" in os.environ:
            config.engine_config.max_overflow = int(os.environ["FLOWFORM_LATENCY_MAX_OVERFLOW"])
        if url.drivername == "postgresql+psycopg":
            config.engine_config.connect_args = (
                {"options": "-c statement_timeout=30000 -c lock_timeout=10000"} if config.bind_key == "response" else {}
            )
            if "FLOWFORM_LATENCY_PREPARE_THRESHOLD" in os.environ:
                config.engine_config.connect_args["prepare_threshold"] = int(os.environ["FLOWFORM_LATENCY_PREPARE_THRESHOLD"])
        if native:
            assert url.drivername == "postgresql+psycopg"
            pool_class = importlib.import_module("psycopg_pool").AsyncConnectionPool
            pool = pool_class(
                url.set(drivername="postgresql").render_as_string(hide_password=False),
                kwargs=config.engine_config.connect_args,
                min_size=1,
                max_size=int(os.environ.get("FLOWFORM_LATENCY_NATIVE_MAX_SIZE", "15")),
                open=False,
                close_returns=True,
                check=pool_class.check_connection if pre_ping else None,
            )
            # NullPool treats each checkout as fresh. Put health checking in the
            # native pool rather than relying on SQLAlchemy's fresh-connection ping.
            config.engine_config.poolclass = NullPool
            config.engine_config.pool_pre_ping = False
            config.create_engine_callable = partial(create_async_engine, async_creator=pool.getconn)
            config.__dict__["lifespan"] = partial(native_lifespan, pool=pool, original=config.lifespan)
            config.__dict__["_latency_native_pool"] = pool
    return configs


async def concurrent_load(origin, *, token, slug, answers, concurrency, iterations, connections):
    """Closed-loop HTTP load; each save worker owns an independent attempt."""
    results = {}
    async with httpx.AsyncClient(
        base_url=origin, timeout=30, trust_env=False, limits=httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    ) as client:
        for operation in ("resolve", "save"):
            credentials = []
            if operation == "save":
                for _ in range(concurrency):
                    response = await client.post("/respondent/submission-sessions", json={"access": {"type": "public_slug", "public_slug": slug}})
                    assert response.status_code == 201
                    credentials.append(response.json()["submission_token"])

            async def one(worker, revision):
                began = perf_counter_ns()
                if operation == "resolve":
                    response = await client.post("/respondent/links/resolve", json={"token": token})
                else:
                    response = await client.put(
                        "/respondent/submission-sessions/current/snapshot",
                        json={"submission_token": credentials[worker], "revision": str(revision), "answers": answers},
                    )
                elapsed = (perf_counter_ns() - began) / 1_000_000
                assert response.status_code == 200, response.text
                return elapsed

            for revision in (1, 2, 3):
                await asyncio.gather(*(one(worker, revision) for worker in range(concurrency)))
            before = connections()
            began = perf_counter_ns()

            async def work(worker):
                return [await one(worker, revision) for revision in range(4, 4 + iterations)]

            batches = await asyncio.gather(*(work(worker) for worker in range(concurrency)))
            wall_seconds = (perf_counter_ns() - began) / 1_000_000_000
            after = connections()
            elapsed = sorted(value for batch in batches for value in batch)
            results[operation] = {
                "concurrency": concurrency,
                "n": len(elapsed),
                "p50_ms": median(elapsed),
                "p95_ms": elapsed[max(0, (len(elapsed) * 95 + 99) // 100 - 1)],
                "max_ms": max(elapsed),
                "requests_per_second": len(elapsed) / wall_seconds,
                "new_physical_connections": {name: after[name] - before[name] for name in before},
            }
    return results
