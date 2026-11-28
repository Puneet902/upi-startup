"""OpenTelemetry tracing (docs/08 §5): HTTP spans via FastAPI instrumentation, and W3C trace context
carried in event headers so a trace follows an order across NATS."""

from collections.abc import Mapping

from fastapi import FastAPI
from opentelemetry import propagate, trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased

_EXCLUDED_URLS = "healthz,readyz,metrics"


def make_tracer_provider(
    service_name: str,
    *,
    exporter: SpanExporter | None = None,
    otlp_endpoint: str | None = None,
    sample_ratio: float = 1.0,
) -> TracerProvider:
    """`exporter` is for tests (exported synchronously); `otlp_endpoint` batches to a collector.
    Neither means spans are created for context propagation but not exported."""
    provider = TracerProvider(
        resource=Resource.create({"service.name": service_name}),
        sampler=ParentBased(TraceIdRatioBased(sample_ratio)),
    )
    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    elif otlp_endpoint:
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=otlp_endpoint)))
    return provider


def setup_tracing(
    service_name: str, *, otlp_endpoint: str | None, sample_ratio: float = 1.0
) -> TracerProvider:
    """Process-wide setup; call once at startup."""
    provider = make_tracer_provider(
        service_name, otlp_endpoint=otlp_endpoint, sample_ratio=sample_ratio
    )
    trace.set_tracer_provider(provider)
    return provider


def instrument_app(app: FastAPI, provider: TracerProvider) -> None:
    FastAPIInstrumentor.instrument_app(app, tracer_provider=provider, excluded_urls=_EXCLUDED_URLS)


def inject_trace_headers(carrier: dict[str, str]) -> dict[str, str]:
    """Add `traceparent`/`tracestate` for the current span to event or HTTP headers."""
    propagate.inject(carrier)
    return carrier


def extract_trace_context(carrier: Mapping[str, str]) -> Context:
    return propagate.extract(carrier)
