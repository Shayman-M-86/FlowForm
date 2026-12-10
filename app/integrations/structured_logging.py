"""Capture request/trace context before queueing, then format JSON on stderr."""

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime

from opentelemetry import trace

request_context: ContextVar[dict[str, object] | None] = ContextVar("flowform_request_context", default=None)


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.__dict__["flowform_context"] = dict(request_context.get() or {})
        span = trace.get_current_span().get_span_context()
        if span.is_valid:
            record.__dict__["flowform_context"].update(trace_id=f"{span.trace_id:032x}", span_id=f"{span.span_id:016x}")
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
            **record.__dict__.get("flowform_context", {}),
        }
        for name in ("request_id", "status", "duration_ms", "event_type"):
            if name in record.__dict__:
                data[name] = record.__dict__[name]
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        if record.exc_text:
            data["exception"] = record.exc_text
        return json.dumps(data, ensure_ascii=False)
