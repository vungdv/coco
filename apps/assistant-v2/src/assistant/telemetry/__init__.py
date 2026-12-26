"""Sends the log, the numbers for monitoring, and a trace, token metrics and the scores of every model run, over OTLP,
by default to the stack in local/obs."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import logs, trace
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.metrics import Meter
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from pydantic_ai import Agent, InstrumentationSettings
from pydantic_evals.online import wait_for_evaluations

_providers: tuple[TracerProvider, MeterProvider, LoggerProvider] | None = None


def _start() -> tuple[TracerProvider, MeterProvider, LoggerProvider]:
    """The SDK, set up once for the process. Each provider sends what is left and stops when the process exits."""
    resource = Resource.create({"service.name": "assistant-v2"})
    tracers = TracerProvider(resource=resource)
    tracers.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    meters = MeterProvider(resource=resource, metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())])
    loggers = LoggerProvider(resource=resource)
    loggers.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    # Global, because Pydantic Evals opens the turn's span and sends its scores with the global providers.
    trace.set_tracer_provider(tracers)
    logs.set_logger_provider(loggers)
    return tracers, meters, loggers


@contextmanager
def telemetry() -> Iterator[Meter]:
    """Record every agent run inside the block, and send it and its scores when the block ends. The meter it gives makes
    the Assistant's own numbers. They are sent in the background: recording one never waits (monitoring 5.2)."""
    global _providers
    _providers = _providers or _start()
    tracers, meters, _ = _providers
    # include_content=False: a customer's words never leave the process this way (Q-SEC-4).
    Agent.instrument_all(InstrumentationSettings(tracer_provider=tracers, meter_provider=meters, include_content=False))
    try:
        yield meters.get_meter("assistant")
    finally:
        Agent.instrument_all(False)
        # Scores are made on background threads after each run; one still running when the process ends is lost.
        asyncio.run(wait_for_evaluations())
        for provider in _providers:
            provider.force_flush()
