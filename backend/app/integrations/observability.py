"""Configure process-wide OpenTelemetry providers and official instrumentors.

Call once per worker. SDK configuration comes from standard OTEL_* environment
variables. Export is opt-in: the SDK captures
URLs, log messages and exceptions without an application privacy filter.
"""

import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, ExitStack, asynccontextmanager
from functools import partial

from litestar import Litestar
from litestar.enums import ScopeType
from litestar.plugins.opentelemetry import OpenTelemetryConfig, OpenTelemetryPlugin
from litestar.types import Scope
from opentelemetry import metrics, trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.logging import LoggingInstrumentor
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from app.core.settings import Settings

# Best-effort telemetry; durable audit trails belong in the database.
audit_log = logging.getLogger("flowform.audit")


def span_details(scope: Scope) -> tuple[str, dict[str, str]]:
    """Method-only span names avoid resource IDs before routing is resolved."""
    return (scope["method"] if scope["type"] == ScopeType.HTTP else "HTTP", {})


@asynccontextmanager
async def telemetry(
    app: Litestar,
    *,
    traces: TracerProvider,
    meters: MeterProvider,
    logs: LoggerProvider,
) -> AsyncGenerator[None]:
    """Instrument for the app's lifetime; every release runs, in reverse order."""
    with ExitStack() as releases:
        releases.callback(traces.shutdown)
        releases.callback(meters.shutdown)
        releases.callback(logs.shutdown)
        AsyncPGInstrumentor().instrument(tracer_provider=traces)
        releases.callback(AsyncPGInstrumentor().uninstrument)
        HTTPXClientInstrumentor().instrument(tracer_provider=traces, meter_provider=meters)
        releases.callback(HTTPXClientInstrumentor().uninstrument)
        # The official handler captures the emitting span's context itself.
        LoggingInstrumentor().instrument(set_logging_format=False)
        releases.callback(LoggingInstrumentor().uninstrument)
        yield


def configure_observability(
    settings: Settings,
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

    plugin = OpenTelemetryPlugin(
        OpenTelemetryConfig(
            tracer_provider=traces,
            meter_provider=meters,
            scope_span_details_extractor=span_details,
            scopes={ScopeType.HTTP},
            exclude=[r"^/api/v1/health(?:/|$)", r"^/metrics(?:/|$)"],
            exclude_spans=["receive", "send"],
        )
    )
    lifespan = partial(telemetry, traces=traces, meters=meters, logs=logs)
    return [plugin], [lifespan]
