"""Opt-in, request-local wall-clock profiling for the HTTP latency benchmark.

No arguments, results, SQL text or credentials are recorded. Nested spans report
both inclusive and exclusive time; only exclusive times may be added together.
"""

import cProfile
import gc
import importlib
import inspect
import os
import time
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path
from queue import Queue

import jwt
from jwt.algorithms import OKPAlgorithm
from litestar._kwargs.kwargs_model import KwargsModel
from litestar.response import Response
from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg
from sqlalchemy.dialects.postgresql.psycopg import PGDialectAsync_psycopg
from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction
from sqlalchemy.pool import Pool

from app.api.middleware.authentication import Auth0AuthenticationMiddleware
from app.capabilities.encryption import material, snapshots
from app.capabilities.encryption.keys import HybridPrivateKey
from app.capabilities.encryption.survey_keys import SurveyKeys
from app.capabilities.encryption.tokens import SubmissionClaims, SubmissionHeader, SubmissionIssuer, SubmissionVerifier
from app.features.respondent.repositories import resolution as respondents
from app.features.respondent.repositories import sessions
from app.features.respondent.services import resolution as links
from app.features.respondent.services import sessions as starts
from app.features.respondent.services import snapshots as saves


@dataclass
class Frame:
    started: int = field(default_factory=time.perf_counter_ns)
    children: int = 0


@dataclass
class RequestProfile:
    inclusive_ns: Counter[str] = field(default_factory=Counter)
    exclusive_ns: Counter[str] = field(default_factory=Counter)
    calls: Counter[str] = field(default_factory=Counter)
    stack: list[Frame] = field(default_factory=list)
    until_body_ms: float = 0
    after_body_ms: float = 0
    gc_ms: float = 0
    gc_collections: Counter[int] = field(default_factory=Counter)


class Timings:
    """Installed only when FLOWFORM_LATENCY_PROFILE=1; pytest restores patches."""

    def __init__(self) -> None:
        self.current: ContextVar[RequestProfile | None] = ContextVar("latency_profile", default=None)
        self.completed: Queue[RequestProfile] = Queue()
        self.cpu = cProfile.Profile() if os.environ.get("FLOWFORM_LATENCY_CPROFILE_REPORT") else None
        self.gc_started = 0
        self.gc_events: list[tuple[int, int, int]] = []
        self.gc_was_enabled = gc.isenabled()
        self.disable_gc = os.environ.get("FLOWFORM_LATENCY_DISABLE_GC") == "1"

    def collect_garbage(self, phase, info) -> None:
        # GC can pause the server even when another thread triggered it.
        if phase == "start":
            self.gc_started = time.perf_counter_ns()
        elif self.gc_started:
            self.gc_events.append((self.gc_started, time.perf_counter_ns(), info["generation"]))
            self.gc_started = 0

    def close(self) -> None:
        gc.callbacks.remove(self.collect_garbage)
        if self.disable_gc and self.gc_was_enabled:
            gc.enable()

    @contextmanager
    def span(self, label: str):
        profile = self.current.get()
        if profile is None:
            yield
            return
        frame = Frame()
        profile.stack.append(frame)
        try:
            yield
        finally:
            elapsed = time.perf_counter_ns() - frame.started
            profile.stack.pop()
            profile.inclusive_ns[label] += elapsed
            profile.exclusive_ns[label] += elapsed - frame.children
            profile.calls[label] += 1
            if profile.stack:
                profile.stack[-1].children += elapsed

    def wrap(self, function, label: str):
        if inspect.iscoroutinefunction(function):

            @wraps(function)
            async def asynchronous(*args, **kwargs):
                with self.span(label):
                    return await function(*args, **kwargs)

            return asynchronous

        @wraps(function)
        def synchronous(*args, **kwargs):
            with self.span(label):
                return function(*args, **kwargs)

        return synchronous

    def middleware(self, app):
        async def measured(scope, receive, send):
            if scope["type"] != "http":
                return await app(scope, receive, send)
            profile = RequestProfile()
            token = self.current.set(profile)
            began = time.perf_counter_ns()
            final_body = None

            async def measured_send(message):
                nonlocal final_body
                if message["type"] == "http.response.body" and not message.get("more_body", False):
                    final_body = time.perf_counter_ns()
                with self.span("framework.send"):
                    await send(message)

            try:
                if self.cpu is not None:
                    self.cpu.enable()
                with self.span("framework.other"):
                    await app(scope, receive, measured_send)
            finally:
                ended = time.perf_counter_ns()
                if final_body is not None:
                    profile.until_body_ms = (final_body - began) / 1_000_000
                    profile.after_body_ms = (ended - final_body) / 1_000_000
                for started, stopped, generation in self.gc_events:
                    overlap = min(ended, stopped) - max(began, started)
                    if overlap > 0:
                        profile.gc_ms += overlap / 1_000_000
                        profile.gc_collections[generation] += 1
                self.current.reset(token)
                if self.cpu is not None:
                    self.cpu.disable()
                self.completed.put(profile)

        return measured

    def write_cpu_profile(self) -> None:
        if self.cpu is not None:
            destination = Path(os.environ["FLOWFORM_LATENCY_CPROFILE_REPORT"])
            destination.parent.mkdir(parents=True, exist_ok=True)
            self.cpu.dump_stats(destination)

    def install(self, monkeypatch, kms_type) -> None:
        gc.callbacks.append(self.collect_garbage)
        if self.disable_gc:
            gc.disable()
        targets = [
            (starts.SessionService, "start", "service.start"),
            (saves.SnapshotService, "save", "service.save"),
            (links, "resolve_link", "service.resolve"),
            (links, "verify_link", "service.verify"),
            (starts, "resolve_entry", "workflow.entry"),
            (starts, "resolve_subject", "workflow.identity"),
            (sessions, "get_entry", "repository.entry"),
            (sessions, "consume_link", "repository.consume_link"),
            (sessions, "create_session", "repository.create_session"),
            (respondents, "get_resolution", "repository.resolve"),
            (respondents, "get_verification", "repository.verify"),
            (respondents, "create_recognized_subject", "repository.create_subject_and_token"),
            (respondents, "insert_recognition", "repository.insert_recognition"),
            (respondents, "revoke_recognition", "repository.revoke_recognition"),
            (respondents, "attach_account", "repository.attach_account"),
            (saves.responses, "save_snapshot", "repository.upsert_snapshot"),
            (starts, "compile_definitions", "validation.compile_definitions"),
            (saves, "validate_snapshot", "validation.answers"),
            (material, "load_public_key", "crypto.load_public_key"),
            (snapshots, "load_public_key", "crypto.load_public_key"),
            (material, "protect_locator", "crypto.protect_locator"),
            (starts, "generate_material", "crypto.material"),
            (saves, "encrypt_snapshot", "crypto.snapshot"),
            (snapshots, "encode_snapshot", "serialization.snapshot"),
            (SurveyKeys, "create", "crypto.provision_survey_keys"),
            (SurveyKeys, "linkage", "kms.linkage"),
            (kms_type, "encrypt", "kms.encrypt"),
            (kms_type, "decrypt", "kms.decrypt"),
            (SubmissionIssuer, "issue", "credential.issue"),
            (SubmissionVerifier, "verify", "credential.verify"),
            (jwt, "encode", "credential.jwt_encode"),
            (jwt, "decode", "credential.jwt_decode"),
            (OKPAlgorithm, "sign", "crypto.jwt_sign"),
            (OKPAlgorithm, "verify", "crypto.jwt_verify"),
            (SubmissionClaims, "model_dump", "serialization.claims_dump"),
            (AsyncSession, "execute", "database.orm_execute"),
            (AsyncSession, "scalar", "database.orm_scalar"),
            (AsyncSession, "scalars", "database.orm_scalars"),
            (AsyncSession, "flush", "database.orm_flush"),
            (AsyncSession, "close", "database.session_close"),
            (AsyncSessionTransaction, "start", "database.transaction_start"),
            (AsyncSessionTransaction, "__aexit__", "database.transaction_exit"),
            (PGDialect_asyncpg, "do_execute", "database.driver_execute"),
            (PGDialect_asyncpg, "do_commit", "database.commit"),
            (PGDialect_asyncpg, "do_rollback", "database.rollback"),
            (PGDialect_asyncpg, "do_ping", "database.pre_ping"),
            (PGDialectAsync_psycopg, "do_execute", "database.driver_execute"),
            (PGDialectAsync_psycopg, "do_commit", "database.commit"),
            (PGDialectAsync_psycopg, "do_rollback", "database.rollback"),
            (PGDialectAsync_psycopg, "do_ping", "database.pre_ping"),
            (Pool, "connect", "database.pool_checkout"),
            (KwargsModel, "to_kwargs", "framework.extract_request"),
            (KwargsModel, "resolve_dependencies", "framework.dependencies"),
            (Response, "to_asgi_response", "framework.encode_response"),
            (Auth0AuthenticationMiddleware, "authenticate_request", "framework.authentication"),
        ]
        for owner, attribute, label in targets:
            monkeypatch.setattr(owner, attribute, self.wrap(getattr(owner, attribute), label))
        if os.environ.get("FLOWFORM_LATENCY_POOL") == "psycopg":
            pool_class = importlib.import_module("psycopg_pool").AsyncConnectionPool
            monkeypatch.setattr(pool_class, "check_connection", staticmethod(self.wrap(pool_class.check_connection, "database.pre_ping")))
        generate = HybridPrivateKey.generate.__func__
        monkeypatch.setattr(HybridPrivateKey, "generate", classmethod(self.wrap(generate, "crypto.generate_key")))
        for model, label in ((SubmissionClaims, "validation.claims"), (SubmissionHeader, "validation.jwt_header")):
            validate = model.model_validate.__func__
            monkeypatch.setattr(model, "model_validate", classmethod(self.wrap(validate, label)))
        for module in (material, snapshots):
            original = module.suite

            def suite(protocol, original=original):
                result = original(protocol)
                return TimedSuite(result, self) if self.current.get() is not None else result

            monkeypatch.setattr(module, "suite", suite)


class TimedSuite:
    """The Rust suite is immutable, so time its native call through this proxy."""

    def __init__(self, suite, timings: Timings) -> None:
        self.suite, self.timings = suite, timings

    def encrypt(self, *args, **kwargs):
        with self.timings.span("crypto.hpke_encrypt"):
            return self.suite.encrypt(*args, **kwargs)
