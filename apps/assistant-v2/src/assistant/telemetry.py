"""Sends a trace and token metrics of every model run over OTLP, by default to the stack in local/obs."""

from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from pydantic_ai import Agent, InstrumentationSettings


@contextmanager
def telemetry() -> Iterator[None]:
    """Record every agent run inside the block, and send what is left when the block ends."""
    resource = Resource.create({"service.name": "assistant-v2"})
    tracers = TracerProvider(resource=resource)
    tracers.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    meters = MeterProvider(resource=resource, metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())])
    # include_content=False: a customer's words never leave the process this way (Q-SEC-4).
    Agent.instrument_all(InstrumentationSettings(tracer_provider=tracers, meter_provider=meters, include_content=False))
    try:
        yield
    finally:
        Agent.instrument_all(False)
        tracers.shutdown()
        meters.shutdown()
