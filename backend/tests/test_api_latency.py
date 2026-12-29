"""Opt-in whole-API latency: the survey lifecycle over real HTTP and Docker PostgreSQL.

FLOWFORM_RUN_API_LATENCY=1 uv run pytest -q -s --disable-warnings tests/test_api_latency.py

An editor creates a project, survey, drafts, publishes and links it; respondents
resolve the link, start, save and complete; the editor reads, lists and exports
the results. Every step is timed with its SQL statements and transactions.
FLOWFORM_API_LATENCY_PROFILE=1 adds a cProfile per scenario (slower; read the
profile for where time goes, the plain run for how long it takes). Only KMS
and Auth0 are substituted: KMS by local AES-GCM wrapping, Auth0 by the
mock_user_auth fixture. See docs/project-knowledge/backend/implementation/api-latency.md.
"""

import asyncio
import cProfile
import io
import json
import os
import pstats
import re
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from statistics import median
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from advanced_alchemy.extensions.litestar import SQLAlchemyPlugin
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import event, insert, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.app import create_app
from app.database.native import NativeDatabase
from app.models.orm import CoreBase, Permission, ResponseBase, User
from app.models.schema.permissions import PERMISSIONS
from tests.latency_support import LocalKMS, Postgres, docker_postgres, http_server, survey_data
from tests.settings_values import make_settings

__all__ = ["docker_postgres"]

pytestmark = [
    pytest.mark.skipif(os.environ.get("FLOWFORM_RUN_API_LATENCY") != "1", reason="opt-in Docker latency test"),
    pytest.mark.filterwarnings("ignore::DeprecationWarning"),
]

SAMPLES = int(os.environ.get("FLOWFORM_API_LATENCY_SAMPLES", "20"))
WARMUP = int(os.environ.get("FLOWFORM_API_LATENCY_WARMUP", "3"))
FIELDS = int(os.environ.get("FLOWFORM_API_LATENCY_FIELDS", "50"))
PROFILE = os.environ.get("FLOWFORM_API_LATENCY_PROFILE") == "1"
REPORT = Path(os.environ.get("FLOWFORM_API_LATENCY_REPORT", ".artifacts/api-latency.json"))
LABEL = "x-latency-label"
PERMISSION_HEADER = "flowform-permission-token"
SCOPE = re.compile(r"^/projects/(\d+)(?:/surveys/(\d+))?")
CACHED = os.environ.get("FLOWFORM_API_LATENCY_PERMISSION_CACHE", "1") == "1"


class Statements:
    """Each database's statements, transactions and connections, with the SQL of
    the request being measured."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = defaultdict(int)
        self.sql: list[str] = []

    def attach(self, name: str, engine: AsyncEngine) -> None:
        @event.listens_for(engine.sync_engine, "before_cursor_execute")
        def before(connection, cursor, statement, parameters, context, executemany) -> None:
            self.counts[f"{name}.sql"] += 1
            self.sql.append(f"[{name}] {' '.join(statement.split())}")

        for kind in ("begin", "commit", "rollback"):
            event.listen(
                engine.sync_engine, kind, lambda connection, kind=kind: self.counts.__setitem__(f"{name}.{kind}", self.counts[f"{name}.{kind}"] + 1)
            )

        @event.listens_for(engine.sync_engine, "connect")
        def connect(dbapi_connection, record) -> None:
            self.counts[f"{name}.connect"] += 1

    def attach_native(self, monkeypatch, settings) -> None:
        """Observe only application queries, excluding the pool's reset SQL."""
        acquire = NativeDatabase.acquire
        seen = set()

        @asynccontextmanager
        async def measured(database, *, stateless=False):
            name = "core" if database.database is settings.database.core else "response"

            def log(record):
                sql = " ".join(record.query.split())
                command = sql.rstrip(";").lower()
                if command in {"begin", "commit", "rollback"}:
                    self.counts[f"{name}.{command}"] += 1
                else:
                    self.counts[f"{name}.sql"] += 1
                    self.sql.append(f"[{name}] {sql}")

            async with acquire(database, stateless=stateless) as conn:
                key = (name, conn.get_server_pid())
                if key not in seen:
                    seen.add(key)
                    self.counts[f"{name}.connect"] += 1
                with conn.query_logger(log):
                    yield conn

        monkeypatch.setattr(NativeDatabase, "acquire", measured)

    def reset(self) -> None:
        self.counts.clear()
        self.sql.clear()


class Profiler:
    """An ASGI wrapper that profiles each labelled request into its scenario's profile.
    Requests are sequential, so one profile is active at a time."""

    def __init__(self, app) -> None:
        self.app = app
        self.profiles: dict[str, cProfile.Profile] = {}

    async def __call__(self, scope, receive, send) -> None:
        label = dict(scope.get("headers", [])).get(LABEL.encode()) if scope["type"] == "http" else None
        if label is None:
            await self.app(scope, receive, send)
            return
        profile = self.profiles.setdefault(label.decode(), cProfile.Profile())
        profile.enable()
        try:
            await self.app(scope, receive, send)
        finally:
            profile.disable()


class Bench:
    def __init__(self, client: httpx.Client, statements: Statements, user: str) -> None:
        self.client = client
        self.statements = statements
        self.admin = {"Authorization": f"Bearer {user}"}
        self.results: dict[str, dict] = {}
        # A client keeps the permission token each guarded response returns and
        # sends it back for the same project or survey, as the frontend does.
        self.grants: dict[tuple, str] = {}

    def call(self, label: str, method: str, path: str, status: int, body=None, headers=None, *, record: bool = True) -> httpx.Response:
        self.statements.reset()
        request_headers = {**(headers or {}), LABEL: label} if record else dict(headers or {})
        scope = SCOPE.match(path)
        scope_key = scope.groups() if scope else None
        if CACHED and scope_key in self.grants:
            request_headers[PERMISSION_HEADER] = self.grants[scope_key]
        started = time.perf_counter_ns()
        response = self.client.request(method, path, json=body, headers=request_headers)
        elapsed = (time.perf_counter_ns() - started) / 1_000_000
        if scope_key is not None and PERMISSION_HEADER in response.headers:
            self.grants[scope_key] = response.headers[PERMISSION_HEADER]
        assert response.status_code == status, f"{label}: {response.status_code} {response.text[:500]}"
        if record:
            result = self.results.setdefault(label, {"samples": [], "counts": [], "sql": None, "response_bytes": len(response.content)})
            result["samples"].append(elapsed)
            result["counts"].append(dict(self.statements.counts))
            result["sql"] = result["sql"] or list(self.statements.sql)
        return response

    def repeat(self, label: str, method: str, path, status: int, body=None, headers=None) -> list[httpx.Response]:
        """``path``, ``body`` and ``headers`` may be callables of the iteration, for
        scenarios that need a fresh resource each time."""
        responses = []
        for iteration in range(WARMUP + SAMPLES):
            value = lambda item: item(iteration) if callable(item) else item  # noqa: E731
            responses.append(self.call(label, method, value(path), status, value(body), value(headers), record=iteration >= WARMUP))
        return responses


def summary(results: dict[str, dict]) -> list[dict]:
    rows = []
    for label, result in results.items():
        samples = sorted(result["samples"])
        counts = result["counts"][-1]
        rows.append(
            {
                "scenario": label,
                "median_ms": round(median(samples), 2),
                "p95_ms": round(samples[max(0, int(len(samples) * 0.95 + 0.5) - 1)], 2),
                "min_ms": round(samples[0], 2),
                "max_ms": round(samples[-1], 2),
                "core_sql": counts.get("core.sql", 0),
                "response_sql": counts.get("response.sql", 0),
                "transactions": counts.get("core.begin", 0) + counts.get("response.begin", 0),
                "response_bytes": result["response_bytes"],
                "sql": result["sql"],
            }
        )
    return rows


def hotspots(profile: cProfile.Profile, limit: int = 25) -> list[str]:
    output = io.StringIO()
    stats = pstats.Stats(profile, stream=output)
    stats.sort_stats("cumulative").print_stats(limit)
    return output.getvalue().splitlines()


async def create_databases(postgres: Postgres) -> tuple[str, str, str]:
    suffix = uuid4().hex
    names = f"api_core_{suffix}", f"api_response_{suffix}"
    admin = create_async_engine(postgres.url("postgres"), isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as connection:
            for database in names:
                await connection.execute(text(f'CREATE DATABASE "{database}"'))  # noqa: S608 - generated identifiers only
    finally:
        await admin.dispose()
    core_url, response_url = postgres.url(names[0]), postgres.url(names[1])
    user_id = str(uuid4())
    core, response = create_async_engine(core_url), create_async_engine(response_url)
    try:
        async with core.begin() as connection:
            await connection.run_sync(CoreBase.metadata.create_all)
            await connection.execute(pg_insert(Permission).values([{"name": name} for name in PERMISSIONS.all()]).on_conflict_do_nothing())
            await connection.execute(insert(User).values(id=user_id, auth0_user_id=f"auth0|{user_id}", email=f"{user_id}@x.io", email_verified=True))
        async with response.begin() as connection:
            await connection.run_sync(ResponseBase.metadata.create_all)
    finally:
        await core.dispose()
        await response.dispose()
    return core_url, response_url, user_id


def run_lifecycle(bench: Bench) -> None:
    content, answers = survey_data(FIELDS)
    admin = bench.admin

    # Baseline: HTTP, middleware and serialisation with no database.
    bench.repeat("health live (no database)", "GET", "/health/live", 200)

    # 1. Projects.
    created = bench.repeat(
        "project create", "POST", "/projects", 201, lambda i: {"name": f"Study {i}", "slug": f"study-{i}-{uuid4().hex[:6]}"}, admin
    )
    project = created[-1].json()["id"]
    p = f"/projects/{project}"
    bench.repeat("project list", "GET", "/projects", 200, headers=admin)
    bench.repeat("project get", "GET", p, 200, headers=admin)
    bench.repeat("project my-permissions", "GET", p + "/my-permissions", 200, headers=admin)
    bench.repeat("members list", "GET", p + "/members", 200, headers=admin)

    # 2. Surveys.
    surveys = bench.repeat("survey create", "POST", p + "/surveys", 201, lambda i: {"title": f"Survey {i}", "visibility": "link_only"}, admin)
    survey = surveys[-1].json()["id"]
    s = f"{p}/surveys/{survey}"
    bench.repeat("survey list", "GET", p + "/surveys", 200, headers=admin)
    bench.repeat("survey get", "GET", s, 200, headers=admin)
    bench.repeat("survey update", "PATCH", s, 200, lambda i: {"title": f"Renamed {i}"}, admin)
    bench.repeat("survey my-permissions", "GET", s + "/my-permissions", 200, headers=admin)

    # 3. Drafts: create, save the whole document, read it back, publish.
    versions = bench.repeat("version create", "POST", s + "/versions", 201, headers=admin)
    numbers = [response.json()["version_number"] for response in versions]
    bench.repeat(
        "version save content", "PUT", lambda i: f"{s}/versions/{numbers[i]}/content", 200, {"expected_revision": 0, "content": content}, admin
    )
    bench.repeat("version get (with content)", "GET", lambda i: f"{s}/versions/{numbers[i]}", 200, headers=admin)
    bench.repeat("version list", "GET", s + "/versions", 200, headers=admin)
    bench.repeat("version publish", "POST", lambda i: f"{s}/versions/{numbers[i]}/publish", 200, headers=admin)

    # 4. Links.
    links = bench.repeat("link create", "POST", s + "/links", 201, lambda i: {"name": f"Link {i}"}, admin)
    link_ids = [response.json()["id"] for response in links]
    bench.repeat("link list", "GET", s + "/links", 200, headers=admin)
    urls = bench.repeat("link url", "GET", lambda i: f"{s}/links/{link_ids[i]}/url", 200, headers=admin)
    bench.repeat("link update", "PATCH", lambda i: f"{s}/links/{link_ids[i]}", 200, {"name": "Renamed"}, admin)
    invitation = parse_qs(urlsplit(urls[-1].json()["url"]).fragment)["invitation"][0]

    # 5-6. Resolution gives the document and the access token.
    resolved = bench.repeat("respondent resolve link", "POST", "/respondent/links/resolve", 200, {"invitation": invitation})
    # 7-8. Each access token starts one session.
    started = bench.repeat(
        "respondent start", "POST", "/respondent/submission-sessions", 201, lambda i: {"access_token": resolved[i].json()["access"]["token"]}
    )
    tokens = [response.json() for response in started]
    # 9. Saves and completion.
    bench.repeat(
        "respondent save (insert)",
        "PUT",
        "/respondent/submission-sessions/current/snapshot",
        200,
        lambda i: {"submission_token": tokens[i]["submission_token"], "revision": "1", "answers": answers},
    )
    bench.repeat(
        "respondent save (replace)",
        "PUT",
        "/respondent/submission-sessions/current/snapshot",
        200,
        lambda i: {"submission_token": tokens[i]["submission_token"], "revision": "2", "answers": answers},
    )
    bench.repeat(
        "respondent complete",
        "POST",
        "/respondent/submission-sessions/current/complete",
        200,
        lambda i: {"completion_token": tokens[i]["completion_token"], "revision": "2"},
    )

    # Results.
    sessions = bench.repeat("submissions list", "GET", s + "/submissions?page_size=25", 200, headers=admin)
    session_ids = [item["id"] for item in sessions[-1].json()["items"]]
    bench.repeat("submission read (decrypt)", "GET", lambda i: f"{s}/submissions/{session_ids[i % len(session_ids)]}/response", 200, headers=admin)
    bench.repeat("export 25 (metadata)", "POST", s + "/submissions/export", 200, {"format": "json", "session_ids": session_ids}, admin)
    bench.repeat(
        "export 25 (decrypted)",
        "POST",
        s + "/submissions/export",
        200,
        {"format": "json", "session_ids": session_ids, "include_decrypted_answer_values": True},
        admin,
    )
    bench.repeat("subjects list", "GET", p + "/subjects", 200, headers=admin)


def test_api_latency(docker_postgres: Postgres, monkeypatch, mock_user_auth):
    core_url, response_url, user_id = asyncio.run(create_databases(docker_postgres))
    kms = LocalKMS(0)
    monkeypatch.setattr("app.core.app.KMS", lambda region, enabled: kms)
    signing_key = (
        Ed25519PrivateKey.generate()
        .private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        .decode()
    )
    settings = make_settings(
        core_url,
        response_url,
        submission={
            "signing_private_key": signing_key,
            "signing_key_id": "latency",
            "verification_keys": {},
            "issuer": "latency:issuer",
            "audience": "latency:snapshot",
            "environment": "latency",
            "store_namespace": "response",
        },
        encryption={"kms_key_arn": "test-encryption", "linkage_kms_key_arn": "test-linkage"},
        auth0={"mgmt_id": None, "mgmt_secret": None},
        email={"from_address": None},
        tracing={"enabled": False},
        logging={"level": "WARNING"},
    )
    statements = Statements()
    statements.attach_native(monkeypatch, settings)
    app = create_app(settings)
    for name, config in zip(("core", "response"), app.plugins.get(SQLAlchemyPlugin).config, strict=True):
        engine = config.get_engine()
        assert isinstance(engine, AsyncEngine)
        statements.attach(name, engine)
    served = Profiler(app) if PROFILE else app
    with http_server(served) as origin, httpx.Client(base_url=origin, timeout=60, trust_env=False) as client:
        bench = Bench(client, statements, user_id)
        run_lifecycle(bench)

    rows = summary(bench.results)
    print(f"\n{'scenario':34} {'median':>8} {'p95':>8} {'core':>5} {'resp':>5} {'tx':>3} {'bytes':>8}")
    for row in rows:
        print(
            f"{row['scenario']:34} {row['median_ms']:8.2f} {row['p95_ms']:8.2f} {row['core_sql']:5} "
            f"{row['response_sql']:5} {row['transactions']:3} {row['response_bytes']:8}"
        )
    report: dict[str, object] = {
        "permission_cache": CACHED,
        "fields": FIELDS,
        "samples": SAMPLES,
        "warmup": WARMUP,
        "postgres": docker_postgres.version,
        "scenarios": rows,
    }
    if isinstance(served, Profiler):
        report["profiles"] = {label: hotspots(profile) for label, profile in served.profiles.items()}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    print(f"\nReport: {REPORT.resolve()}")
