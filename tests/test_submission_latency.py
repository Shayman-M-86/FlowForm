"""Opt-in latency measurements over real HTTP and Docker PostgreSQL.

FLOWFORM_RUN_SUBMISSION_LATENCY=1 uv run pytest -q -s tests/test_submission_latency.py
Every entry is measured with and without a subject (recognition) token in the
browser: public slug, general link, private link and authenticated link. Link
resolution is measured for every link kind. Only KMS and Auth0 are substituted. Repositories, transactions, signing and
hybrid encryption run unchanged. Docker owns all databases created here.
"""

import asyncio
import copy
import importlib.metadata
import json
import math
import os
import platform
import shutil
import socket
import subprocess
import threading
import time
from collections import Counter
from collections.abc import Generator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from secrets import token_bytes, token_hex, token_urlsafe
from statistics import median
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn
from advanced_alchemy.extensions.litestar import SQLAlchemyPlugin
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import event, func, insert, select, text, update
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.capabilities.encryption.recovery import ResponseRecovery
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.capabilities.respondents.service import COOKIE_NAME
from app.core.app import create_app
from app.core.settings import Settings
from app.integrations.kms import KMS
from app.models.orm import (
    CoreBase,
    EncryptedResponse,
    Project,
    ProjectSubject,
    ProjectSubjectToken,
    ResponseBase,
    ResponseStore,
    SubmissionSession,
    Survey,
    SurveyKeyVersion,
    SurveyLink,
    SurveyVersion,
    User,
)
from app.models.schema.submissions import SubmissionSnapshot

pytestmark = [
    pytest.mark.submission_latency,
    pytest.mark.skipif(os.environ.get("FLOWFORM_RUN_SUBMISSION_LATENCY") != "1", reason="opt-in Docker latency test"),
]

RESOLVE = "/respondent/links/resolve"
START = "/respondent/submission-sessions"
SAVE = "/respondent/submission-sessions/current/snapshot"
FIELD_COUNTS = [int(value) for value in os.environ.get("FLOWFORM_LATENCY_FIELDS", "50").split(",")]
ENTRIES = ("public", "general", "private", "authenticated")
LINKS = ENTRIES[1:]


def docker_command() -> str:
    configured = os.environ.get("FLOWFORM_DOCKER")
    executable = configured or shutil.which("docker") or shutil.which("docker.exe")
    if executable is None:
        desktop = Path("/mnt/wsl/docker-desktop/cli-tools/usr/bin/docker")
        executable = str(desktop) if desktop.is_file() else None
    if executable is None:
        pytest.fail("Docker CLI unavailable; enable Docker Desktop WSL integration or set FLOWFORM_DOCKER to its executable")
    return executable


@dataclass
class Postgres:
    executable: str
    container: str
    password: str = field(repr=False)
    port: int
    image: str
    version: str
    image_id: str

    def url(self, database: str) -> str:
        return f"postgresql+asyncpg://postgres:{self.password}@127.0.0.1:{self.port}/{database}"


@pytest.fixture(scope="session")
def docker_postgres() -> Iterator[Postgres]:
    executable = docker_command()
    image = os.environ.get("FLOWFORM_LATENCY_POSTGRES_IMAGE", "postgres:17")
    password = token_hex(24)
    name = f"flowform-submission-latency-{uuid4().hex[:12]}"

    def docker(*arguments: str, check: bool = True, timeout: int = 120) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - explicit user-selected Docker executable; no shell interpolation
            [executable, *arguments], check=check, capture_output=True, text=True, timeout=timeout
        )

    try:
        container = docker(
            "run", "--detach", "--name", name, "--publish", "127.0.0.1::5432", "--env", f"POSTGRES_PASSWORD={password}", image
        ).stdout.strip()
        deadline = time.monotonic() + 45
        # The image's temporary initialization server accepts Unix sockets;
        # TCP readiness waits for the final server after initialization.
        while docker("exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", check=False).returncode:
            if time.monotonic() >= deadline:
                pytest.fail("Disposable PostgreSQL did not become ready within 45 seconds")
            time.sleep(0.25)
        port = int(docker("port", container, "5432/tcp").stdout.strip().rsplit(":", 1)[1])
        version = docker("exec", container, "psql", "-U", "postgres", "-Atc", "SHOW server_version").stdout.strip()
        image_id = docker("inspect", container, "--format", "{{.Image}}").stdout.strip()
        yield Postgres(executable, container, password, port, image, version, image_id)
    finally:
        # The generated name belongs to this fixture; anonymous image volumes
        # are removed too. Existing containers/databases are never selected.
        docker("rm", "--force", "--volumes", name, check=False, timeout=30)


class LocalKMS(KMS):
    """Authenticated local wrapping. Optional delay is per simulated KMS call."""

    def __init__(self, delay_ms: float) -> None:
        super().__init__("test", enabled=False)
        self.root = AESGCM(token_bytes(32))
        self.delay_ms = delay_ms
        self.calls: Counter[str] = Counter()

    @asynccontextmanager
    async def connected(self):
        yield self

    async def encrypt(self, key_id: str, plaintext: bytes, context: dict[str, str]) -> tuple[bytes, str]:
        self.calls["encrypt"] += 1
        await asyncio.sleep(self.delay_ms / 1000)
        nonce = token_bytes(12)
        return nonce + self.root.encrypt(nonce, plaintext, json.dumps(context, sort_keys=True).encode()), key_id

    async def decrypt(self, key_arn: str, ciphertext: bytes, context: dict[str, str]) -> bytes:
        self.calls["decrypt"] += 1
        await asyncio.sleep(self.delay_ms / 1000)
        return self.root.decrypt(ciphertext[:12], ciphertext[12:], json.dumps(context, sort_keys=True).encode())


@dataclass
class DatabaseActivity:
    statements: dict[str, int] = field(default_factory=dict)
    cursor_ms: float = 0
    begins: int = 0
    commits: int = 0
    rollbacks: int = 0

    def since(self, earlier: DatabaseActivity) -> DatabaseActivity:
        return DatabaseActivity(
            dict(Counter(self.statements) - Counter(earlier.statements)),
            self.cursor_ms - earlier.cursor_ms,
            self.begins - earlier.begins,
            self.commits - earlier.commits,
            self.rollbacks - earlier.rollbacks,
        )


class SQLCapture:
    def __init__(self) -> None:
        self.databases = {"core": DatabaseActivity(), "response": DatabaseActivity()}

    def attach(self, name: str, engine: AsyncEngine) -> None:
        activity = self.databases[name]

        @event.listens_for(engine.sync_engine, "before_cursor_execute")
        def before(connection: Connection, cursor, statement: str, parameters, context, executemany: bool) -> None:
            connection.info["latency_query_started"] = time.perf_counter_ns()

        @event.listens_for(engine.sync_engine, "after_cursor_execute")
        def after(connection: Connection, cursor, statement: str, parameters, context, executemany: bool) -> None:
            activity.cursor_ms += (time.perf_counter_ns() - connection.info.pop("latency_query_started")) / 1_000_000
            operation = statement.lstrip().split(None, 1)[0].upper()
            activity.statements[operation] = activity.statements.get(operation, 0) + 1

        @event.listens_for(engine.sync_engine, "begin")
        def begin(connection: Connection) -> None:
            activity.begins += 1

        @event.listens_for(engine.sync_engine, "commit")
        def commit(connection: Connection) -> None:
            activity.commits += 1

        @event.listens_for(engine.sync_engine, "rollback")
        def rollback(connection: Connection) -> None:
            activity.rollbacks += 1


@dataclass
class Sample:
    elapsed_ms: float
    databases: dict[str, DatabaseActivity]
    kms_calls: dict[str, int]
    request_bytes: int
    response_bytes: int


def measured(
    client: httpx.Client, capture: SQLCapture, kms: LocalKMS, method: str, path: str, body: dict, status: int, headers: dict[str, str] | None = None
) -> tuple[httpx.Response, Sample]:
    before = copy.deepcopy(capture.databases)
    kms_before = kms.calls.copy()
    started = time.perf_counter_ns()
    response = client.request(method, path, json=body, headers=headers)
    elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
    assert response.status_code == status, response.text
    sample = Sample(
        elapsed_ms,
        {name: activity.since(before[name]) for name, activity in capture.databases.items()},
        dict(kms.calls - kms_before),
        len(response.request.content),
        len(response.content),
    )
    return response, sample


@contextmanager
def http_server(app) -> Generator[str]:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, timeout_graceful_shutdown=5))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 30
        while not server.started:
            if not thread.is_alive() or time.monotonic() >= deadline:
                pytest.fail("Latency test HTTP server failed to start")
            time.sleep(0.01)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        assert not thread.is_alive(), "Latency test HTTP server did not stop"


def survey_data(field_count: int) -> tuple[dict, list[dict]]:
    blocks, answers = [], []
    for index in range(field_count):
        identity = str(UUID(int=index + 100))
        if index % 3 == 0:
            interaction, spec, value = {"kind": "short_text"}, {"type": "string", "required": True}, "A" * 64
        elif index % 3 == 1:
            interaction, spec, value = {"kind": "number"}, {"type": "integer", "required": True, "constraints": {"min": 0, "max": 100}}, 42
        else:
            option = str(UUID(int=index + 10_000))
            interaction = {"kind": "multiple_choice", "options": [{"id": "a", "uuid": option, "label": "Option A"}]}
            spec, value = {"type": "choice_set", "required": True}, [option]
        blocks.append(
            {
                "id": f"block-{index}",
                "type": "input",
                "field": {"id": f"field-{index}", "uuid": identity, "prompt": "Question", "interaction": interaction, "answerSpec": spec},
            }
        )
        answers.append({"field_uuid": identity, "state": "answered", "answer_value": value})
    return {"title": "Latency survey", "sections": [{"id": "main", "title": "Questions", "blocks": blocks}]}, answers


@dataclass
class Visit:
    """One respondent arriving: how they enter, and what their browser and session carry."""

    access: dict
    cookie: str | None = field(default=None, repr=False)
    user: str | None = None

    def headers(self) -> dict[str, str]:
        headers = {"Cookie": f"{COOKIE_NAME}={self.cookie}"} if self.cookie else {}
        return headers | ({"Authorization": f"Bearer {self.user}"} if self.user else {})


def scenario(entry: str, recognized: bool) -> str:
    return f"{entry}_{'with_subject_token' if recognized else 'no_subject_token'}"


@dataclass
class Seeded:
    core_url: str = field(repr=False)
    response_url: str = field(repr=False)
    slug: str
    visits: dict[str, list[Visit]] = field(repr=False)
    answers: list[dict]

    @property
    def assigned(self) -> int:
        return sum(len(self.visits[scenario(entry, recognized)]) for entry in ("private", "authenticated") for recognized in (False, True))


async def seed(postgres: Postgres, field_count: int, attempts: int) -> Seeded:
    suffix = uuid4().hex
    core_name, response_name = f"latency_core_{suffix}", f"latency_response_{suffix}"
    admin = create_async_engine(postgres.url("postgres"), isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as connection:
            for database in (core_name, response_name):
                # Identifiers contain only fixed prefixes and our generated UUID.
                await connection.execute(text(f'CREATE DATABASE "{database}"'))  # noqa: S608
    finally:
        await admin.dispose()
    core_url, response_url = postgres.url(core_name), postgres.url(response_name)
    core, response = create_async_engine(core_url), create_async_engine(response_url)
    content, answers = survey_data(field_count)
    general_token = token_urlsafe(32)
    visits: dict[str, list[Visit]] = {}
    try:
        async with core.begin() as connection:
            await connection.run_sync(CoreBase.metadata.create_all)
            project_id = (await connection.execute(insert(Project).values(name="Latency study", slug="latency").returning(Project.id))).scalar_one()
            store_id = (
                await connection.execute(
                    insert(ResponseStore)
                    .values(project_id=project_id, name="Responses", store_type="platform", connection_reference={"bind_key": "response"})
                    .returning(ResponseStore.id)
                )
            ).scalar_one()
            survey_id = (
                await connection.execute(
                    insert(Survey)
                    .values(
                        project_id=project_id,
                        title="Latency survey",
                        visibility="public",
                        public_slug="latency-survey",
                        default_response_store_id=store_id,
                    )
                    .returning(Survey.id)
                )
            ).scalar_one()
            version_id = (
                await connection.execute(
                    insert(SurveyVersion)
                    .values(survey_id=survey_id, version_number=1, status="published", content=content)
                    .returning(SurveyVersion.id)
                )
            ).scalar_one()
            await connection.execute(update(Survey).where(Survey.id == survey_id).values(published_version_id=version_id))
            await connection.execute(
                insert(SurveyLink).values(
                    project_id=project_id, survey_id=survey_id, name="General", token=general_token, link_type="general", assignment_source="manual"
                )
            )
            # Each visit gets its own person. A subject token is a live recognition
            # token for the subject the visit lands on, so the browser is a returning one.
            for entry in ENTRIES:
                for recognized in (False, True):
                    name = scenario(entry, recognized)
                    visits[name] = []
                    for index in range(attempts):
                        user_id = uuid4() if entry == "authenticated" else None
                        if user_id is not None:
                            await connection.execute(
                                insert(User).values(id=user_id, auth0_user_id=f"auth0|{user_id}", email=f"{user_id}@x.io", email_verified=True)
                            )
                        subject_id = None
                        if entry in ("private", "authenticated") or recognized:
                            subject_id = (
                                await connection.execute(
                                    insert(ProjectSubject)
                                    .values(project_id=project_id, subject_code=f"{name}-{index}", user_id=user_id)
                                    .returning(ProjectSubject.id)
                                )
                            ).scalar_one()
                        cookie = token_urlsafe(32) if recognized else None
                        if cookie is not None:
                            await connection.execute(
                                insert(ProjectSubjectToken).values(
                                    project_subject_id=subject_id,
                                    token_hash=sha256(cookie.encode()).hexdigest(),
                                    expires_at=datetime.now(UTC) + timedelta(days=365),
                                )
                            )
                        access: dict = {"type": "public_slug", "public_slug": "latency-survey"}
                        if entry == "general":
                            access = {"type": "link_token", "token": general_token}
                        elif entry in ("private", "authenticated"):
                            access = {"type": "link_token", "token": token_urlsafe(32)}
                            await connection.execute(
                                insert(SurveyLink).values(
                                    project_id=project_id,
                                    survey_id=survey_id,
                                    name=f"{name} {index}",
                                    token=access["token"],
                                    link_type=entry,
                                    assignment_source="manual",
                                    assigned_subject_id=subject_id,
                                )
                            )
                        visits[name].append(Visit(access, cookie, str(user_id) if user_id else None))
        async with response.begin() as connection:
            await connection.run_sync(ResponseBase.metadata.create_all)
    finally:
        await core.dispose()
        await response.dispose()
    return Seeded(core_url, response_url, "latency-survey", visits, answers)


async def verify_persistence(data: Seeded, completion_token: str, expected: dict, kms: LocalKMS) -> None:
    core, response = create_async_engine(data.core_url), create_async_engine(data.response_url)
    try:
        async with async_sessionmaker(core, expire_on_commit=False)() as session:
            record = (
                await session.scalars(
                    select(SubmissionSession).where(SubmissionSession.completion_token_hash == sha256(completion_token.encode()).hexdigest())
                )
            ).one()
            key = (
                await session.scalars(
                    select(SurveyKeyVersion).where(SurveyKeyVersion.survey_id == record.survey_id, SurveyKeyVersion.version == record.key_version)
                )
            ).one()
            recovery = ResponseRecovery(SurveyKeys(kms, "latency", None, None), "response")
            locator = await recovery.locator(record, key)
            assert (
                await session.scalar(
                    select(func.count()).select_from(SurveyLink).where(SurveyLink.link_type != "general", SurveyLink.used_at.is_not(None))
                )
            ) == data.assigned
        async with async_sessionmaker(response, expire_on_commit=False)() as session:
            row = (await session.scalars(select(EncryptedResponse).where(EncryptedResponse.response_locator == locator))).one()
            assert row.revision == 2
            restored = await recovery.decrypt(record, key, row, locator)
            assert restored == SubmissionSnapshot.model_validate(expected)
    finally:
        await core.dispose()
        await response.dispose()


def percentile(values: list[float], fraction: float) -> float:
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)]


def summarize(samples: list[Sample]) -> dict[str, Any]:
    elapsed = [sample.elapsed_ms for sample in samples]
    return {
        "n": len(samples),
        "p50_ms": median(elapsed),
        "p95_ms": percentile(elapsed, 0.95),
        "min_ms": min(elapsed),
        "max_ms": max(elapsed),
        "core_sql_p50": median(sum(sample.databases["core"].statements.values()) for sample in samples),
        "response_sql_p50": median(sum(sample.databases["response"].statements.values()) for sample in samples),
        "cursor_ms_p50": median(sum(activity.cursor_ms for activity in sample.databases.values()) for sample in samples),
        "request_bytes_p50": median(sample.request_bytes for sample in samples),
        "response_bytes_p50": median(sample.response_bytes for sample in samples),
    }


@pytest.fixture(scope="session")
def latency_report() -> Iterator[list[dict]]:
    cases: list[dict] = []
    yield cases
    if cases:
        destination = Path(os.environ.get("FLOWFORM_LATENCY_REPORT", ".artifacts/submission-latency.json"))
        destination.parent.mkdir(parents=True, exist_ok=True)
        report = {
            "schema_version": 1,
            "recorded_at": datetime.now(UTC).isoformat(),
            "transport": "loopback HTTP to Uvicorn",
            "kms": "local AES-GCM substitute; optional artificial per-call delay",
            "sql_capture": "SQLAlchemy cursor and transaction events, not wire round trips",
            "runtime": {
                "python": platform.python_version(),
                "platform": platform.platform(),
                "cpu_count": os.cpu_count(),
                "packages": {name: importlib.metadata.version(name) for name in ("cryptography", "SQLAlchemy", "asyncpg", "uvicorn", "litestar")},
            },
            "cases": cases,
        }
        destination.write_text(json.dumps(report, indent=2) + "\n")
        print(f"\nLatency report: {destination.resolve()}")


@pytest.mark.parametrize("field_count", FIELD_COUNTS, ids=lambda count: f"{count}-fields")
def test_submission_latency(docker_postgres: Postgres, latency_report: list[dict], field_count: int, monkeypatch, mock_user_auth, health_settings):
    samples = int(os.environ.get("FLOWFORM_LATENCY_SAMPLES", "20"))
    warmup = int(os.environ.get("FLOWFORM_LATENCY_WARMUP", "3"))
    delay_ms = float(os.environ.get("FLOWFORM_LATENCY_KMS_DELAY_MS", "0"))
    assert 1 <= field_count <= 1000 and 1 <= samples <= 1000 and 0 <= warmup <= 100 and math.isfinite(delay_ms) and delay_ms >= 0
    data = asyncio.run(seed(docker_postgres, field_count, samples + warmup))
    kms = LocalKMS(delay_ms)
    monkeypatch.setattr("app.core.app.KMS", lambda region, enabled: kms)
    signing_key = (
        Ed25519PrivateKey.generate()
        .private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        .decode()
    )
    values: dict = {
        **health_settings,
        "_env_file": None,
        "core_database_url": data.core_url,
        "response_database_url": data.response_url,
        "submission_signing_private_key": signing_key,
        "submission_signing_key_id": "latency",
        "submission_verification_keys": {},
        "submission_issuer": "latency:issuer",
        "submission_audience": "latency:snapshot",
        "submission_environment": "latency",
        "submission_store_namespace": "response",
        "submission_encryption_kms_key": "test-encryption",
        "submission_linkage_kms_key": "test-linkage",
        "auth0_management_client_id": None,
        "auth0_management_client_secret": None,
        "email_from_address": None,
        "otel_sdk_disabled": True,
        "log_level": "WARNING",
    }
    app = create_app(Settings(**values))
    capture = SQLCapture()
    plugin = app.plugins.get(SQLAlchemyPlugin)
    for name, config in zip(("core", "response"), plugin.config, strict=True):
        engine = config.get_engine()
        assert isinstance(engine, AsyncEngine)
        capture.attach(name, engine)
    resolves = [scenario(entry, recognized) for entry in LINKS for recognized in (False, True)]
    starts = [scenario(entry, recognized) for entry in ENTRIES for recognized in (False, True)]
    measurements: dict[str, list[Sample]] = {
        name: []
        for name in (
            *(f"resolve {name}" for name in resolves),
            "start first (creates survey key)",
            *(f"start {name}" for name in starts),
            "save first",
            "save insert",
            "save replace",
        )
    }
    with http_server(app) as origin, httpx.Client(base_url=origin, timeout=30, trust_env=False) as client:
        # Resolution is read-only. It runs before any start, which would consume the assigned links.
        for name in resolves:
            for iteration, visit in enumerate(data.visits[name]):
                body = {"token": visit.access["token"]}
                resolved, sample = measured(client, capture, kms, "POST", RESOLVE, body, 200, visit.headers())
                assert resolved.json()["survey"]["title"] == "Latency survey"
                assert sample.databases["core"].statements == {"SELECT": 1}, sample.databases["core"].statements
                assert not sample.databases["response"].statements and not sample.kms_calls
                if iteration >= warmup:
                    measurements[f"resolve {name}"].append(sample)
        initial, sample = measured(client, capture, kms, "POST", START, {"access": {"type": "public_slug", "public_slug": data.slug}}, 201)
        measurements["start first (creates survey key)"].append(sample)
        assert not sample.databases["response"].statements
        initial_body = initial.json()
        _, sample = measured(
            client, capture, kms, "PUT", SAVE, {"submission_token": initial_body["submission_token"], "revision": "1", "answers": data.answers}, 200
        )
        measurements["save first"].append(sample)
        assert not sample.databases["core"].statements and not sample.kms_calls
        latest = None
        for name in starts:
            for iteration, visit in enumerate(data.visits[name]):
                started, start_sample = measured(client, capture, kms, "POST", START, {"access": visit.access}, 201, visit.headers())
                assert not start_sample.databases["response"].statements
                # A returning browser keeps its token; a new one is issued a token.
                assert (COOKIE_NAME in started.cookies) is (visit.cookie is None), name
                credentials = started.json()
                body = {"submission_token": credentials["submission_token"], "revision": "1", "answers": data.answers}
                _, insert_sample = measured(client, capture, kms, "PUT", SAVE, body, 200)
                answers = copy.deepcopy(data.answers)
                answers[0]["answer_value"] = f"Updated answer {iteration}"
                body = {"submission_token": credentials["submission_token"], "revision": "2", "answers": answers}
                _, update_sample = measured(client, capture, kms, "PUT", SAVE, body, 200)
                latest = credentials["completion_token"], body
                for saved in (insert_sample, update_sample):
                    assert not saved.databases["core"].statements and not saved.kms_calls
                    assert saved.databases["response"].statements == {"INSERT": 1}
                    assert saved.databases["response"].commits == 1
                if iteration >= warmup:
                    measurements[f"start {name}"].append(start_sample)
                    measurements["save insert"].append(insert_sample)
                    measurements["save replace"].append(update_sample)
        # Equal revision is rejected by PostgreSQL; read/decrypt afterward proves
        # the final complete snapshot actually committed rather than only returning 200.
        assert latest is not None
        completion_token, final_body = latest
        assert client.put(SAVE, json=final_body).status_code == 409
        asyncio.run(verify_persistence(data, completion_token, {"answers": final_body["answers"]}, kms))
    summaries = {name: summarize(values) for name, values in measurements.items()}
    latency_report.append(
        {
            "fields": field_count,
            "postgres_image": docker_postgres.image,
            "postgres_version": docker_postgres.version,
            "postgres_image_id": docker_postgres.image_id,
            "warmup_per_scenario": warmup,
            "samples_per_start_scenario": samples,
            "kms_delay_ms": delay_ms,
            "summary": summaries,
            "samples": {name: [asdict(value) for value in values] for name, values in measurements.items()},
        }
    )
    print(f"\n{field_count} fields; PostgreSQL {docker_postgres.version}; simulated KMS delay {delay_ms:g} ms/call")
    print(f"{'Operation':46} {'n':>4} {'p50 ms':>9} {'p95 ms':>9} {'core SQL':>9} {'resp SQL':>9} {'out KB':>8}")
    for name, summary in summaries.items():
        print(
            f"{name:46} {summary['n']:4} {summary['p50_ms']:9.2f} {summary['p95_ms']:9.2f} {summary['core_sql_p50']:9g}"
            f" {summary['response_sql_p50']:9g} {summary['response_bytes_p50'] / 1024:8.1f}"
        )
