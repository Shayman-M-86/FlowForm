"""Validation fixture, before: a copy of app/integrations/observability.py.

Configure process-wide OpenTelemetry providers and official instrumentors.

Call once per worker. SDK configuration comes from standard OTEL_* environment
variables. Export is opt-in: the SDK captures
URLs, log messages and exceptions without an application privacy filter.
"""

import logging
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from litestar import Litestar
from litestar.enums import ScopeType
from litestar.plugins.opentelemetry import OpenTelemetryConfig, OpenTelemetryPlugin
from opentelemetry import metrics, trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.logging import LoggingInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.settings import Settings

# Best-effort telemetry; durable audit trails belong in the database.
audit_log = logging.getLogger("flowform.audit")


def configure_observability(
    settings: Settings,
    engines: Sequence[AsyncEngine],
) -> tuple[
    list[OpenTelemetryPlugin],
    list[Callable[[Litestar], AbstractAsyncContextManager[None]]],
]:
    """Build telemetry products when enabled by the application's settings."""
    if not settings.flowform.tracing.enabled:
        return [], []

    resource = Resource.create()
    traces = TracerProvider(resource=resource)
    traces.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(traces)

    meters = MeterProvider(
        resource=resource,
        metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())],
    )
    metrics.set_meter_provider(meters)

    logs = LoggerProvider(resource=resource)
    logs.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    set_logger_provider(logs)

    @asynccontextmanager
    async def telemetry(app: Litestar) -> AsyncGenerator[None]:
        try:
            # The instrumentor still declares SQLAlchemy < 2.1. Integration
            # tests cover this application's queries on the locked 2.1 release.
            SQLAlchemyInstrumentor().instrument(
                engines=[engine.sync_engine for engine in engines],
                tracer_provider=traces,
                meter_provider=meters,
                skip_dep_check=True,
            )
            HTTPXClientInstrumentor().instrument(tracer_provider=traces, meter_provider=meters)
            # The official handler captures the emitting span's context itself.
            LoggingInstrumentor().instrument(set_logging_format=False)
            yield
        finally:
            LoggingInstrumentor().uninstrument()
            HTTPXClientInstrumentor().uninstrument()
            SQLAlchemyInstrumentor().uninstrument()
            logs.shutdown()
            meters.shutdown()
            traces.shutdown()

    plugin = OpenTelemetryPlugin(
        OpenTelemetryConfig(
            tracer_provider=traces,
            meter_provider=meters,
            # Method-only names avoid resource IDs before routing is resolved.
            scope_span_details_extractor=lambda scope: (
                scope["method"] if scope["type"] == ScopeType.HTTP else "HTTP",
                {},
            ),
            scopes={ScopeType.HTTP},
            exclude=[r"^/health(?:/|$)", r"^/metrics(?:/|$)"],
            exclude_spans=["receive", "send"],
        )
    )
    return [plugin], [telemetry]
