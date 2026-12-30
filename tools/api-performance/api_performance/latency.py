"""Sequential lifecycle benchmark over loopback HTTP and disposable PostgreSQL."""

import cProfile
import io
import json
import pstats
import re
import secrets
import socket
import threading
import time
from collections import defaultdict
from contextlib import asynccontextmanager, contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import uvicorn
from app.database.native import NativeDatabase
from flowform_cache import SurveyPublicKeyCache

from .runner import REPOSITORY, docker, docker_executable, initialize_databases
from .support import LocalKMS, settings, stats, survey_data

LABEL = "x-latency-label"
PERMISSION_HEADER = "flowform-permission-token"
SCOPE = re.compile(r"^/api/v1/projects/(\d+)(?:/surveys/(\d+))?")
# Parent operations supply state. Only requested operations are timed.
PARENTS = {
    "http": None,
    "project-create": None,
    "project-list": "project-create",
    "project-get": "project-create",
    "project-permissions": "project-create",
    "members": "project-create",
    "survey-create": "project-create",
    "survey-list": "survey-create",
    "survey-get": "survey-create",
    "survey-update": "survey-create",
    "survey-permissions": "survey-create",
    "version-create": "survey-create",
    "version-save": "version-create",
    "version-get": "version-save",
    "version-list": "version-save",
    "publish": "version-save",
    "link-create": "publish",
    "link-list": "link-create",
    "link-url": "link-create",
    "link-update": "link-create",
    "resolve": "link-url",
    "start": "resolve",
    "save-insert": "start",
    "save": "save-insert",
    "complete": "save",
    "submissions": "complete",
    "decrypt": "submissions",
    "export": "submissions",
    "export-decrypted": "submissions",
    "subjects": "complete",
}


@contextmanager
def http_server(app):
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
                raise RuntimeError("Benchmark HTTP server failed to start")
            time.sleep(0.01)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        assert not thread.is_alive(), "Benchmark HTTP server did not stop"


class Statements:
    """Each database's statements, transactions, with the SQL of
    the request being measured."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = defaultdict(int)
        self.sql: list[str] = []

    def capture(self, settings):
        """Observe only application queries, excluding the pool's reset SQL."""
        acquire = NativeDatabase.acquire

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
                with conn.query_logger(log):
                    yield conn

        return patch.object(NativeDatabase, "acquire", measured)

    def reset(self) -> None:
        self.counts.clear()
        self.sql.clear()

    def snapshot(self):
        return {
            "core_sql": self.counts["core.sql"],
            "response_sql": self.counts["response.sql"],
            "transactions": self.counts["core.begin"] + self.counts["response.begin"],
            "sql": self.sql.copy(),
        }


class Profiler:
    """An ASGI wrapper that profiles each labelled request into its scenario's profile.
    Requests are sequential, so one profile is active at a time."""

    def __init__(self, app) -> None:
        self.app = app
        self.recording = False
        self.profiles: dict[str, cProfile.Profile] = {}

    async def __call__(self, scope, receive, send) -> None:
        label = dict(scope.get("headers", [])).get(LABEL.encode()) if scope["type"] == "http" else None
        if label is None or not self.recording:
            await self.app(scope, receive, send)
            return
        name = label.decode()
        if name not in self.profiles:
            self.profiles[name] = cProfile.Profile()
        profile = self.profiles[name]
        profile.enable()
        try:
            await self.app(scope, receive, send)
        finally:
            profile.disable()


class Bench:
    def __init__(self, client: httpx.Client, user: str, args, statements=None) -> None:
        self.args = args
        self.selected = set(args.operations)
        self.required = set()
        for operation in args.operations:
            while operation:
                self.required.add(operation)
                operation = PARENTS[operation]
        self.client = client
        self.statements = statements
        self.admin = {"Authorization": f"Bearer {user}"}
        self.results: dict[str, dict] = {}
        self.queries = {}
        # A client keeps the permission token each guarded response returns and
        # sends it back for the same project or survey, as the frontend does.
        self.grants: dict[tuple, str] = {}

    def call(self, label: str, method: str, path: str, status: int, body=None, headers=None, *, record: bool = True) -> httpx.Response:
        if self.statements:
            self.statements.reset()
        request_headers = {**(headers or {}), LABEL: label} if record else dict(headers or {})
        scope = SCOPE.match(path)
        scope_key = scope.groups() if scope else None
        if not self.args.no_permission_cache and scope_key in self.grants:
            request_headers[PERMISSION_HEADER] = self.grants[scope_key]
        started = time.perf_counter_ns()
        response = self.client.request(method, path, json=body, headers=request_headers)
        elapsed = (time.perf_counter_ns() - started) / 1_000_000
        if scope_key is not None and PERMISSION_HEADER in response.headers:
            self.grants[scope_key] = response.headers[PERMISSION_HEADER]
        if response.status_code != status:
            raise RuntimeError(f"{label}: expected {status}, got {response.status_code}")
        if record:
            result = self.results.setdefault(label, {"samples": [], "response_bytes": len(response.content)})
            result["samples"].append(elapsed)
            if self.statements and label not in self.queries:
                self.queries[label] = self.statements.snapshot()
        return response

    def repeat(self, label: str, method: str, path, status: int, body=None, headers=None) -> list[httpx.Response]:
        """``path``, ``body`` and ``headers`` may be callables of the iteration, for
        scenarios that need a fresh resource each time."""
        if label not in self.required:
            return []
        responses = []
        measured = label in self.selected
        # A new draft/session is required for every downstream mutation.
        count = self.args.warmup + self.args.samples
        if not measured:
            if label in {"project-create", "survey-create", "publish", "submissions"}:
                count = 1
            if label in {"version-create", "version-save"} and not self.selected.intersection({"version-save", "version-get", "publish"}):
                count = 1
            if label in {"link-create", "link-url"} and not self.selected.intersection({"link-url", "link-update"}):
                count = 1
        for iteration in range(count):
            value = lambda item: item(iteration) if callable(item) else item  # noqa: E731
            responses.append(
                self.call(label, method, value(path), status, value(body), value(headers), record=measured and iteration >= self.args.warmup)
            )
        return responses


def summary(results):
    return [{"scenario": label, "response_bytes": result["response_bytes"], **stats(result["samples"])} for label, result in results.items()]


def hotspots(profile: cProfile.Profile, limit: int = 25) -> list[str]:
    output = io.StringIO()
    stats = pstats.Stats(profile, stream=output)
    stats.sort_stats("cumulative").print_stats(limit)
    return output.getvalue().splitlines()


def run_lifecycle(bench: Bench) -> None:
    content, answers = survey_data(bench.args.fields, bench.args.survey)
    admin = bench.admin

    # Baseline: HTTP, middleware and serialisation with no database.
    bench.repeat("http", "GET", "/api/v1/health/live", 200)

    # 1. Projects.
    created = bench.repeat(
        "project-create", "POST", "/api/v1/projects", 201, lambda i: {"name": f"Study {i}", "slug": f"study-{i}-{uuid4().hex[:6]}"}, admin
    )
    if not created:
        return
    project = created[-1].json()["id"]
    p = f"/api/v1/projects/{project}"
    bench.repeat("project-list", "GET", "/api/v1/projects", 200, headers=admin)
    bench.repeat("project-get", "GET", p, 200, headers=admin)
    bench.repeat("project-permissions", "GET", p + "/my-permissions", 200, headers=admin)
    bench.repeat("members", "GET", p + "/members", 200, headers=admin)

    # 2. Surveys.
    surveys = bench.repeat("survey-create", "POST", p + "/surveys", 201, lambda i: {"title": f"Survey {i}", "visibility": "link_only"}, admin)
    if not surveys:
        return
    survey = surveys[-1].json()["id"]
    s = f"{p}/surveys/{survey}"
    bench.repeat("survey-list", "GET", p + "/surveys", 200, headers=admin)
    bench.repeat("survey-get", "GET", s, 200, headers=admin)
    bench.repeat("survey-update", "PATCH", s, 200, lambda i: {"title": f"Renamed {i}"}, admin)
    bench.repeat("survey-permissions", "GET", s + "/my-permissions", 200, headers=admin)

    # 3. Drafts: create, save the whole document, read it back, publish.
    versions = bench.repeat("version-create", "POST", s + "/versions", 201, headers=admin)
    numbers = [response.json()["version_number"] for response in versions]
    bench.repeat("version-save", "PUT", lambda i: f"{s}/versions/{numbers[i]}/content", 200, {"expected_revision": 0, "content": content}, admin)
    bench.repeat("version-get", "GET", lambda i: f"{s}/versions/{numbers[i]}", 200, headers=admin)
    bench.repeat("version-list", "GET", s + "/versions", 200, headers=admin)
    bench.repeat("publish", "POST", lambda i: f"{s}/versions/{numbers[i]}/publish", 200, headers=admin)

    # 4. Links.
    links = bench.repeat("link-create", "POST", s + "/links", 201, lambda i: {"name": f"Link {i}"}, admin)
    link_ids = [response.json()["id"] for response in links]
    bench.repeat("link-list", "GET", s + "/links", 200, headers=admin)
    urls = bench.repeat("link-url", "GET", lambda i: f"{s}/links/{link_ids[i]}/url", 200, headers=admin)
    bench.repeat("link-update", "PATCH", lambda i: f"{s}/links/{link_ids[i]}", 200, {"name": "Renamed"}, admin)
    if not urls:
        return
    invitation = parse_qs(urlsplit(urls[-1].json()["url"]).fragment)["invitation"][0]

    # 5-6. Resolution gives the document and the access token.
    resolved = bench.repeat("resolve", "POST", "/api/v1/respondent/links/resolve", 200, {"invitation": invitation})
    # 7-8. Each access token starts one session.
    started = bench.repeat(
        "start", "POST", "/api/v1/respondent/submission-sessions", 201, lambda i: {"access_token": resolved[i].json()["access"]["token"]}
    )
    tokens = [response.json() for response in started]
    # 9. Saves and completion.
    bench.repeat(
        "save-insert",
        "PUT",
        "/api/v1/respondent/submission-sessions/current/snapshot",
        200,
        lambda i: {"submission_token": tokens[i]["submission_token"], "revision": "1", "answers": answers},
    )
    bench.repeat(
        "save",
        "PUT",
        "/api/v1/respondent/submission-sessions/current/snapshot",
        200,
        lambda i: {"submission_token": tokens[i]["submission_token"], "revision": "2", "answers": answers},
    )
    bench.repeat(
        "complete",
        "POST",
        "/api/v1/respondent/submission-sessions/current/complete",
        200,
        lambda i: {"completion_token": tokens[i]["completion_token"], "revision": "2"},
    )

    # Results.
    sessions = bench.repeat("submissions", "GET", s + "/submissions?page_size=25", 200, headers=admin)
    bench.repeat("subjects", "GET", p + "/subjects", 200, headers=admin)
    if not sessions:
        return
    session_ids = [item["id"] for item in sessions[-1].json()["items"]]
    bench.repeat("decrypt", "GET", lambda i: f"{s}/submissions/{session_ids[i % len(session_ids)]}/response", 200, headers=admin)
    bench.repeat("export", "POST", s + "/submissions/export", 200, {"format": "json", "session_ids": session_ids}, admin)
    bench.repeat(
        "export-decrypted",
        "POST",
        s + "/submissions/export",
        200,
        {"format": "json", "session_ids": session_ids, "include_decrypted_answer_values": True},
        admin,
    )


@contextmanager
def local_api(args):
    from app.core.app import create_app

    executable = docker_executable(args.docker)
    identity = secrets.token_hex(6)
    db = f"flowform-perf-{identity}-db"
    password = secrets.token_hex(24)
    cache = f"latency-{identity}"
    user = str(uuid4())

    async def verify_request(*, headers):
        return {"sub": f"auth0|{user}", "https://flow-form.com.au/user_id": headers["authorization"].removeprefix("Bearer ")}

    try:
        docker(
            executable,
            "run",
            "-d",
            "--name",
            db,
            "--publish",
            "127.0.0.1::5432",
            "-e",
            f"POSTGRES_PASSWORD={password}",
            "-v",
            f"{REPOSITORY / 'schema'}:/schema:ro",
            args.postgres_image,
        )
        initialize_databases(executable, db)
        port = int(docker(executable, "port", db, "5432/tcp").stdout.strip().rsplit(":", 1)[1])
        url = f"postgresql+asyncpg://postgres:{password}@127.0.0.1:{port}/new_"
        docker(
            executable,
            "exec",
            db,
            "psql",
            "-U",
            "postgres",
            "-d",
            "new_core",
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            f"INSERT INTO users(id, auth0_user_id, email, email_verified) VALUES ('{user}', 'auth0|{user}', '{user}@benchmark.invalid', true)",
        )
        runtime = {key: secrets.token_hex(32) for key in ("root", "secret", "signing")}
        config = settings(runtime, url + "core", url + "response", cache)
        with (
            patch("app.core.app.KMS", return_value=LocalKMS(runtime["root"])),
            patch("app.api.middleware.authentication.create_auth0_client", return_value=SimpleNamespace(verify_request=verify_request)),
        ):
            yield create_app(config), config, user
    finally:
        docker(executable, "rm", "--force", "--volumes", db, check=False, timeout=30)
        SurveyPublicKeyCache(cache).unlink()


def run_latency(args):
    output = args.output or REPOSITORY / ".artifacts" / f"latency-{time.time_ns()}"
    output.mkdir(parents=True, exist_ok=False)
    report = {"mode": "latency", "options": vars(args)}
    with local_api(args) as (app, config, user):
        served = Profiler(app) if args.profile else app
        with http_server(served) as origin, httpx.Client(base_url=origin, timeout=60, trust_env=False) as client:
            bench = Bench(client, user, args)
            run_lifecycle(bench)
            rows = summary(bench.results)
            if set(bench.results) != bench.selected:
                raise RuntimeError(f"Missing measurements: {bench.selected - set(bench.results)}")
            for row in rows:
                print(f"{row['scenario']:24} median {row['median_ms']:8.2f} ms  p95 {row['p95_ms']:8.2f} ms")
            report["scenarios"] = rows
            path = output / "latency.json"
            path.write_text(json.dumps(report, indent=2, default=str) + "\n")
            if args.profile or args.sql:
                if args.profile:
                    served.recording = True
                statements = Statements() if args.sql else None
                diagnostic = Bench(client, user, args, statements)
                with statements.capture(config) if args.sql else nullcontext():
                    run_lifecycle(diagnostic)
                if args.sql:
                    report["queries"] = diagnostic.queries
                if args.profile:
                    report["profiles"] = {label: hotspots(profile) for label, profile in served.profiles.items()}
                path.write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(f"Report: {path.resolve()}")
