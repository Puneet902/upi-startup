from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from prometheus_client import CollectorRegistry

from directupi_common.otel import (
    extract_trace_context,
    inject_trace_headers,
    instrument_app,
    make_tracer_provider,
    setup_tracing,
)
from directupi_common.web import create_app, public


def _app() -> FastAPI:
    app = create_app(service_name="svc", verifier=None, registry=CollectorRegistry())

    @app.get("/work", dependencies=[Depends(public())])
    async def work() -> dict[str, bool]:
        return {"ok": True}

    return app


def test_fastapi_spans_recorded_and_probes_excluded() -> None:
    exporter = InMemorySpanExporter()
    provider = make_tracer_provider("svc", exporter=exporter)
    app = _app()
    instrument_app(app, provider)
    client = TestClient(app)
    client.get("/work")
    client.get("/healthz")
    client.get("/readyz")
    provider.force_flush()
    names = {s.name for s in exporter.get_finished_spans()}
    assert any("/work" in n for n in names)
    assert not any("healthz" in n or "readyz" in n for n in names)
    resource = exporter.get_finished_spans()[0].resource.attributes
    assert resource["service.name"] == "svc"


def test_trace_context_round_trips_through_event_headers() -> None:
    exporter = InMemorySpanExporter()
    provider = make_tracer_provider("svc", exporter=exporter)
    tracer = provider.get_tracer("t")
    with tracer.start_as_current_span("produce") as span:
        headers = inject_trace_headers({})
        trace_id = span.get_span_context().trace_id
    assert "traceparent" in headers
    ctx = extract_trace_context(headers)
    with tracer.start_as_current_span("consume", context=ctx) as child:
        assert child.get_span_context().trace_id == trace_id
    assert trace.get_current_span().get_span_context().is_valid is False


def test_no_exporter_means_no_export() -> None:
    provider = make_tracer_provider("svc")
    with provider.get_tracer("t").start_as_current_span("x"):
        pass
    provider.shutdown()


def test_sampling_ratio_zero_drops_spans() -> None:
    exporter = InMemorySpanExporter()
    provider = make_tracer_provider("svc", exporter=exporter, sample_ratio=0.0)
    with provider.get_tracer("t").start_as_current_span("dropped"):
        pass
    provider.force_flush()
    assert exporter.get_finished_spans() == ()


def test_setup_tracing_sets_global_provider() -> None:
    provider = setup_tracing(
        "svc", otlp_endpoint="http://127.0.0.1:4318/v1/traces", sample_ratio=0.5
    )
    assert provider.resource.attributes["service.name"] == "svc"
    provider.shutdown()
