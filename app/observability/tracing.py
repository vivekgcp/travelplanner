"""OpenTelemetry distributed tracing setup for local dev and Google Cloud Trace."""

from __future__ import annotations

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
)

from app.config.settings import AppSettings, get_settings

_TRACING_CONFIGURED = False


def configure_tracing(
    settings: AppSettings | None = None,
    exporter: SpanExporter | None = None,
    force: bool = False,
) -> TracerProvider:
    """Configure OpenTelemetry TracerProvider.

    In GCP with `ENABLE_CLOUD_TRACE=true`, exports spans via `CloudTraceSpanExporter`.
    Locally, configures a lightweight SDK TracerProvider (or a custom exporter
    passed in by unit tests) so trace_id/span_id propagation always works.
    """
    global _TRACING_CONFIGURED
    current = trace.get_tracer_provider()
    if isinstance(current, TracerProvider):
        if exporter is not None:
            current.add_span_processor(SimpleSpanProcessor(exporter))
        _TRACING_CONFIGURED = True
        return current
    if _TRACING_CONFIGURED and not force:
        return TracerProvider()

    cfg = settings or get_settings()
    resource = Resource.create(
        {
            "service.name": "travel-itinerary-planner",
            "service.version": "0.1.0",
            "deployment.environment": "gcp" if cfg.has_real_gcp_project else "local",
        }
    )
    provider = TracerProvider(resource=resource)

    active_exporter = exporter
    if (
        active_exporter is None
        and cfg.enable_cloud_trace
        and cfg.has_real_gcp_project
    ):
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

            active_exporter = CloudTraceSpanExporter(
                project_id=cfg.google_cloud_project
            )
        except Exception:
            active_exporter = None

    if active_exporter is not None:
        provider.add_span_processor(BatchSpanProcessor(active_exporter))

    trace.set_tracer_provider(provider)
    _TRACING_CONFIGURED = True
    return provider


def get_tracer(name: str = "travel_planner") -> trace.Tracer:
    """Return an OpenTelemetry tracer for creating linked spans."""
    configure_tracing()
    return trace.get_tracer(name)
