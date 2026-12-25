"""Sends the reader's traces, metrics and logs over OTLP when `OTEL_EXPORTER_OTLP_ENDPOINT` is set (AGENTS.md P3), for
example `http://localhost:4318` for the stack in `local/obs`. With it unset nothing is sent and `NOOP` stands in, so
a shop computer with no collector never logs a failed export.

What is sent never holds a customer's words or a chat's title: spans and metrics carry the queue's name, a state and
an error type; log lines are the ones the console shows, behind the same secret filter.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import context
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.logs import Logger as OtelLogger
from opentelemetry.logs import LogRecord, SeverityNumber
from opentelemetry.metrics import Counter, Histogram, Meter, NoOpMeter
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import NoOpTracer, Tracer

from zalo_reader.logs import RedactSecrets

SERVICE_NAME = "zalo-reader"
SECONDS = [0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0]  # a poll can scroll a whole history

_SEVERITY = {
    logging.DEBUG: SeverityNumber.DEBUG,
    logging.INFO: SeverityNumber.INFO,
    logging.WARNING: SeverityNumber.WARN,
    logging.ERROR: SeverityNumber.ERROR,
    logging.CRITICAL: SeverityNumber.FATAL,
}


class Telemetry:
    """The tracer and the metric instruments the reader records with."""

    tracer: Tracer
    meter: Meter  # for channel_numbers.py
    polls: Counter
    poll_duration: Histogram
    published: Counter
    publish_duration: Histogram

    def __init__(self, tracer: Tracer, meter: Meter) -> None:
        self.tracer = tracer
        self.meter = meter
        self.polls = meter.create_counter("zalo_reader.polls", description="Polls of Zalo Web, by the state they found")
        self.poll_duration = meter.create_histogram(
            "zalo_reader.poll.duration",
            unit="s",
            description="One poll: reading the open chat, scrolling its history, opening the next chat",
            explicit_bucket_boundaries_advisory=SECONDS,
        )
        self.published = meter.create_counter(
            "zalo_reader.events.published", description="Events put on the queue, by queue and error type"
        )
        self.publish_duration = meter.create_histogram(
            "zalo_reader.publish.duration",
            unit="s",
            description="One publish, including the waits while the queue is out of reach",
            explicit_bucket_boundaries_advisory=SECONDS,
        )


NOOP = Telemetry(NoOpTracer(), NoOpMeter("zalo_reader"))


class OtlpLogHandler(logging.Handler):
    """Sends each log line over OTLP, tied to the span that is current when it is written."""

    def __init__(self, logger: OtelLogger) -> None:
        super().__init__(logging.INFO)
        self._logger = logger

    def emit(self, record: logging.LogRecord) -> None:
        attributes = {"logger.name": record.name}
        if record.exc_info:
            attributes["exception.stacktrace"] = record.exc_text or logging.Formatter().formatException(record.exc_info)
        self._logger.emit(
            LogRecord(
                timestamp=int(record.created * 1e9),
                context=context.get_current(),
                severity_text=record.levelname,
                severity_number=_SEVERITY.get(record.levelno, SeverityNumber.INFO),
                body=record.getMessage(),
                attributes=attributes,
            )
        )


@contextmanager
def telemetry(secrets: list[str] | None = None) -> Iterator[Telemetry]:
    """Record inside the block and send what is left when it ends. `secrets` never reach a log line sent."""
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        yield NOOP
        return
    resource = Resource.create({"service.name": SERVICE_NAME})
    tracers = TracerProvider(resource=resource)
    tracers.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    meters = MeterProvider(resource=resource, metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())])
    loggers = LoggerProvider(resource=resource)
    loggers.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    handler = OtlpLogHandler(loggers.get_logger(SERVICE_NAME))
    handler.addFilter(RedactSecrets(secrets or []))
    logging.getLogger().addHandler(handler)
    try:
        yield Telemetry(tracers.get_tracer(SERVICE_NAME), meters.get_meter(SERVICE_NAME))
    finally:
        logging.getLogger().removeHandler(handler)
        for provider in (tracers, meters, loggers):
            provider.shutdown()
