"""Structured JSON logging with automatic PII scrubbing and OTel trace correlation.

Produces GCP Cloud Logging-compatible JSON records (`severity`, `timestamp`,
`trace_id`, `span_id`, `event`, plus structured metadata) instead of plain prints.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog
from opentelemetry import trace

from app.config.settings import get_settings
from app.observability.pii import get_pii_redactor

_CONFIGURED = False


def _inject_otel_trace_context(
    _logger: Any, _method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Attach active OpenTelemetry trace_id and span_id to every log line."""
    span = trace.get_current_span()
    ctx = span.get_span_context() if span else None
    if ctx and ctx.is_valid:
        event_dict["trace_id"] = format(ctx.trace_id, "032x")
        event_dict["span_id"] = format(ctx.span_id, "016x")
    return event_dict


def _map_cloud_logging_severity(
    _logger: Any, method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Normalize level into GCP Cloud Logging's `severity` field."""
    event_dict["severity"] = method_name.upper()
    return event_dict


def _scrub_pii_processor(
    _logger: Any, _method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Scrub PII from all log fields before serialization."""
    redactor = get_pii_redactor()
    return redactor.redact_payload(event_dict)


def configure_structured_logging(force: bool = False) -> None:
    """Configure structlog to emit PII-scrubbed JSON logs to stdout."""
    global _CONFIGURED
    if _CONFIGURED and not force:
        return

    settings = get_settings()
    level = getattr(logging, settings.log_level.upper(), logging.INFO)

    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=level,
        force=True,
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _map_cloud_logging_severity,
            _inject_otel_trace_context,
            _scrub_pii_processor,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=False,
    )
    _CONFIGURED = True


def get_logger(name: str = "travel_planner") -> Any:
    """Return a structured JSON logger bound with component name."""
    configure_structured_logging()
    return structlog.get_logger(component=name)
