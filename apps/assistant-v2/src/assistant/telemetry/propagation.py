"""The trace of an event, which started where the event was made (W3C Trace Context)."""

from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import context
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator


@contextmanager
def in_trace_of(traceparent: str | None) -> Iterator[None]:
    """Make the event's trace current: a span opened in the block joins it. With no `traceparent`, a new one starts."""
    carrier = {"traceparent": traceparent} if traceparent else {}
    token = context.attach(TraceContextTextMapPropagator().extract(carrier))
    try:
        yield
    finally:
        context.detach(token)
