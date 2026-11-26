import asyncio
import logging
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from litestar import get
from litestar.di import NamedDependency
from litestar.exceptions import PermissionDeniedException
from litestar.params import SkipValidation
from litestar.plugins.opentelemetry import OpenTelemetryPlugin
from litestar.testing import TestClient
from opentelemetry import metrics, trace
from opentelemetry._logs import get_logger_provider
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.logging import LoggingInstrumentor
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.resources import SERVICE_NAME
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.test.globals_test import (
    reset_logging_globals,
    reset_metrics_globals,
    reset_trace_globals,
)
from opentelemetry.trace import SpanKind, StatusCode
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.guards.permissions.guard import PermissionGuard
from app.api.guards.permissions.tokens import Grant
from app.core.app import create_app
from app.core.settings import Settings
from app.integrations.observability import audit_log

SECRET_PARAMETER = "s3cr3t-value"


def make_settings(health_settings, **overrides):
    # Raw env-style inputs: pydantic coerces them, which type checkers cannot see.
    values: dict[str, Any] = {
        **health_settings,
        "core_database_url": "sqlite+aiosqlite:///:memory:",
        "response_database_url": "sqlite+aiosqlite:///:memory:",
        **overrides,
    }
    return Settings(**values)


@pytest.fixture
def sdk_enabled(monkeypatch):
    """Undo the conftest default: a disabled SDK hands out no-op tracers."""
    monkeypatch.delenv("OTEL_SDK_DISABLED")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "flowform-api")


@pytest.fixture
def exporters(sdk_enabled, monkeypatch):
    """Collect telemetry in memory, with fresh globals for each test."""
    spans, logs = InMemorySpanExporter(), InMemoryLogRecordExporter()
    reader = InMemoryMetricReader()
    monkeypatch.setattr(
        "app.integrations.observability.OTLPSpanExporter", lambda: spans
    )
    monkeypatch.setattr("app.integrations.observability.OTLPLogExporter", lambda: logs)
    monkeypatch.setattr("app.integrations.observability.OTLPMetricExporter", object)
    monkeypatch.setattr(
        "app.integrations.observability.PeriodicExportingMetricReader",
        lambda _exporter: reader,
    )
    reset_trace_globals()
    reset_logging_globals()
    reset_metrics_globals()
    yield SimpleNamespace(spans=spans, logs=logs, metrics=reader)
    reset_trace_globals()
    reset_logging_globals()
    reset_metrics_globals()


@pytest.fixture
def traced_app(health_settings, exporters):
    return create_app(make_settings(health_settings, otel_sdk_disabled=False))


def attribute_values(items) -> str:
    return " ".join(str(v) for item in items for v in (item.attributes or {}).values())


def otel_handlers() -> list[logging.Handler]:
    return [h for h in logging.getLogger().handlers if isinstance(h, LoggingHandler)]


def test_telemetry_is_disabled_by_default(health_settings, monkeypatch):
    monkeypatch.delenv("OTEL_SDK_DISABLED")
    app = create_app(make_settings(health_settings))
    assert not any(isinstance(p, OpenTelemetryPlugin) for p in app.plugins)
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200
        assert not otel_handlers()
        assert logging.getLogger().handlers  # Ordinary local logging still works.
    assert not isinstance(trace.get_tracer_provider(), TracerProvider)


def test_method_only_request_names_and_parameterized_query_spans(traced_app, exporters):
    @get("/probe/{item:int}", opt={"exclude_from_auth": True})
    async def probe(
        item: int, core_session: NamedDependency[SkipValidation[AsyncSession]]
    ) -> None:
        await core_session.execute(text("SELECT :secret"), {"secret": SECRET_PARAMETER})

    traced_app.register(probe)
    assert any(isinstance(p, OpenTelemetryPlugin) for p in traced_app.plugins)
    with TestClient(traced_app) as client:
        for item in (7, 8):
            assert client.get(f"/probe/{item}").status_code == 200
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 200

    # Shutdown flushes the batch processor.
    spans = exporters.spans.get_finished_spans()
    servers = [s for s in spans if s.kind is SpanKind.SERVER]
    assert len(servers) == 2
    assert {s.name for s in servers} == {"GET"}

    # No ASGI send/receive spans, and no spans for health probes or their queries.
    assert not any(" http " in s.name for s in spans)
    assert not any("/health" in s.name for s in spans)
    assert not any(s.attributes.get("db.statement") == "SELECT 1" for s in spans)

    queries = [s for s in spans if s.attributes.get("db.statement") == "SELECT ?"]
    assert len(queries) == 2
    assert {q.parent.span_id for q in queries} == {s.context.span_id for s in servers}
    assert SECRET_PARAMETER not in attribute_values(queries)

    # The provider is shut down: later spans are dropped, not exported.
    with trace.get_tracer(__name__).start_as_current_span("after-shutdown"):
        pass
    assert len(exporters.spans.get_finished_spans()) == len(spans)


def test_logs_are_exported_with_the_trace_of_their_request(traced_app, exporters):
    @get("/logged", opt={"exclude_from_auth": True})
    async def logged() -> None:
        logging.getLogger("flowform.probe").info(
            "Probe logged", extra={"resource_type": "survey"}
        )
        logging.getLogger("sqlalchemy.engine").warning("Third-party warning")
        logging.getLogger("flowform.probe").debug("Below the level")
        audit_log.warning("Permission denied", extra={"resource_type": "survey"})

    traced_app.register(logged)
    with TestClient(traced_app) as client:
        assert client.get("/logged").status_code == 200
        assert len(otel_handlers()) == 1
    assert not otel_handlers()  # removed on shutdown

    [server] = [
        s for s in exporters.spans.get_finished_spans() if s.kind is SpanKind.SERVER
    ]
    records = {r.log_record.body: r for r in exporters.logs.get_finished_logs()}
    assert "Below the level" not in records

    for body, logger in (
        ("Probe logged", "flowform.probe"),
        ("Third-party warning", "sqlalchemy.engine"),
        ("Permission denied", "flowform.audit"),
    ):
        record = records[body]
        assert record.log_record.trace_id == server.context.trace_id
        assert record.log_record.span_id == server.context.span_id
        assert record.instrumentation_scope.name == logger
        assert record.resource.attributes[SERVICE_NAME] == "flowform-api"

    probe = records["Probe logged"].log_record
    assert probe.attributes["resource_type"] == "survey"
    assert len(exporters.logs.get_finished_logs()) == 3
    assert records["Third-party warning"].log_record.severity_text == "WARN"


def test_basic_metrics_use_the_shared_resource_and_exclude_health(
    traced_app, exporters
):
    @get("/metric-probe", opt={"exclude_from_auth": True})
    async def probe() -> None:
        pass

    traced_app.register(probe)
    with TestClient(traced_app) as client:
        assert client.get("/metric-probe").status_code == 200
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 200
        data = exporters.metrics.get_metrics_data()
        assert data is not None
        meter_provider = metrics.get_meter_provider()
        tracer_provider = trace.get_tracer_provider()
        assert isinstance(meter_provider, MeterProvider)
        assert isinstance(tracer_provider, TracerProvider)
        assert meter_provider.force_flush()
        assert data.resource_metrics[0].resource is tracer_provider.resource
        durations = [
            metric
            for resource in data.resource_metrics
            for scope in resource.scope_metrics
            for metric in scope.metrics
            if metric.name in {"http.server.duration", "http.server.request.duration"}
        ]
        assert durations
        assert all(
            sum(point.count for point in metric.data.data_points) == 1
            for metric in durations
        )


def test_unhandled_exceptions_are_exported_as_errors(traced_app, exporters):
    @get("/boom", opt={"exclude_from_auth": True})
    async def boom() -> None:
        raise RuntimeError("boom")

    traced_app.register(boom)
    with TestClient(traced_app, raise_server_exceptions=False) as client:
        assert client.get("/boom").status_code == 500

    [error] = [
        r.log_record
        for r in exporters.logs.get_finished_logs()
        if "Uncaught exception" in str(r.log_record.body)
    ]
    assert error.severity_text == "ERROR"
    assert error.attributes["exception.message"] == "boom"
    assert "RuntimeError: boom" in error.attributes["exception.stacktrace"]


@pytest.mark.parametrize("service_name", ["flowform-api", "flowform-worker"])
def test_configuration_comes_from_standard_environment_variables(
    health_settings, exporters, monkeypatch, service_name
):
    monkeypatch.setenv("OTEL_SERVICE_NAME", service_name)
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "deployment.environment.name=test")
    monkeypatch.setenv("OTEL_TRACES_SAMPLER", "traceidratio")
    monkeypatch.setenv("OTEL_TRACES_SAMPLER_ARG", "0.25")
    monkeypatch.setenv("OTEL_ATTRIBUTE_COUNT_LIMIT", "2")

    app = create_app(make_settings(health_settings, otel_sdk_disabled=False))
    with TestClient(app):
        provider = trace.get_tracer_provider()
        assert isinstance(provider, TracerProvider)
        logger_provider = get_logger_provider()
        assert isinstance(logger_provider, LoggerProvider)
        assert provider.resource is logger_provider.resource
        assert provider.resource.attributes[SERVICE_NAME] == service_name
        assert provider.resource.attributes["deployment.environment.name"] == "test"
        assert "TraceIdRatioBased{0.25}" in provider.sampler.get_description()
        # Sampling is tested above; this span always records to check SDK limits.
        provider.sampler = ALWAYS_ON
        with provider.get_tracer(__name__).start_as_current_span(
            "limited", attributes={"a": 1, "b": 2, "c": 3}
        ):
            pass
    [span] = exporters.spans.get_finished_spans()
    assert len(span.attributes) == 2


def test_outbound_http_is_traced_and_instrumentation_is_removed_on_shutdown(
    traced_app, exporters
):
    @get("/outbound", opt={"exclude_from_auth": True})
    async def outbound() -> None:
        # Nothing listens on port 1: the call fails fast without leaving the host.
        async with httpx.AsyncClient() as client:
            with pytest.raises(httpx.ConnectError):
                await client.get("http://127.0.0.1:1/.well-known/jwks.json")

    traced_app.register(outbound)
    with TestClient(traced_app) as client:
        assert client.get("/outbound").status_code == 200
        assert HTTPXClientInstrumentor().is_instrumented_by_opentelemetry
        assert SQLAlchemyInstrumentor().is_instrumented_by_opentelemetry
        assert LoggingInstrumentor().is_instrumented_by_opentelemetry

    assert not HTTPXClientInstrumentor().is_instrumented_by_opentelemetry
    assert not SQLAlchemyInstrumentor().is_instrumented_by_opentelemetry
    assert not LoggingInstrumentor().is_instrumented_by_opentelemetry
    spans = exporters.spans.get_finished_spans()
    [server] = [s for s in spans if s.kind is SpanKind.SERVER]
    [call] = [
        s for s in spans if s.kind is SpanKind.CLIENT and "http.url" in s.attributes
    ]
    assert call.attributes["http.url"] == "http://127.0.0.1:1/.well-known/jwks.json"
    assert call.parent.span_id == server.context.span_id


def test_authorization_span_records_only_low_cardinality_outcomes(
    traced_app, exporters, monkeypatch
):
    granted = Grant(
        sub="auth0|actor",
        user_id=41,
        project_id=42,
        survey_id=43,
        permissions=frozenset({"survey:view"}),
    )
    lookups = iter([granted, None])

    async def get_grant(session, auth0_user_id, project_id, survey_id):
        return next(lookups)

    monkeypatch.setattr("app.api.guards.permissions.repository.get_grant", get_grant)
    guard = PermissionGuard(
        SecretStr("test-only-permission-signing-key-32-bytes"), async_sessionmaker()
    )
    # Duck-typed stand-ins for the Litestar handler and connection.
    handler: Any = SimpleNamespace(
        opt={"permission": "survey:view", "resource": "survey"}
    )

    def connection() -> Any:
        return SimpleNamespace(
            user="auth0|actor",
            path_params={"project_id": 42, "survey_id": 43},
            headers={},
            state=SimpleNamespace(),
        )

    async def run():
        await guard(connection(), handler)
        with pytest.raises(PermissionDeniedException):
            await guard(connection(), handler)

    with TestClient(traced_app):
        asyncio.run(run())

    allowed, denied = exporters.spans.get_finished_spans()
    assert allowed.name == denied.name == "authorization.check"
    assert dict(allowed.attributes) == {
        "flowform.authorization.resource": "survey",
        "flowform.authorization.permission": "survey:view",
        "flowform.authorization.cache": "miss",
        "flowform.authorization.outcome": "granted",
    }
    assert denied.attributes["flowform.authorization.outcome"] == "denied"
    # A denial is expected: not an error, no exception event.
    assert denied.status.status_code is StatusCode.UNSET
    assert not denied.events
    assert "auth0|actor" not in attribute_values([allowed, denied])
