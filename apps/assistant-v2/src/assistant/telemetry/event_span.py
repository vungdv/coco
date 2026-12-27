"""The span around the handling of one event: the model's turn, the calls to the order book and the log line. It joins
the trace that started where the event was made, and its status says whether the event was handled successfully.

Names follow the OpenTelemetry messaging conventions, as the numbers do (assistant.telemetry.numbers)."""

from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.trace import Span, SpanKind, StatusCode

from assistant.event import CloudEvent
from assistant.failures import Failure
from assistant.handled import Handled
from assistant.telemetry.propagation import in_trace_of

_tracer = trace.get_tracer("assistant")


@contextmanager
def event_span(event: CloudEvent, inbox: str | None) -> Iterator[Span]:
    """`inbox` is None for an event of a type the Assistant does not read: the queue does not say where it came from."""
    attributes = {"messaging.system.name": "supabase", "messaging.operation.name": "process"}
    if inbox:
        attributes["messaging.destination.name"] = inbox
    # record_exception=False: an error's message may quote a customer's words (Q-SEC-4). `failed` records its type.
    with (
        in_trace_of(event.traceparent),
        _tracer.start_as_current_span(
            f"process {inbox}" if inbox else "process",
            kind=SpanKind.CONSUMER,
            attributes=attributes,
            record_exception=False,
            set_status_on_exception=False,
        ) as span,
    ):
        yield span


def handled(span: Span, outcome: Handled) -> None:
    """The event has its outcome. OK only for a success: with any other outcome the status stays unset, as the try
    itself did not break."""
    if outcome.succeeded:
        span.set_status(StatusCode.OK)


def failed(span: Span, error: Exception) -> None:
    """The try broke, and the event goes back to the queue."""
    span.set_attribute("error.type", error.error_type if isinstance(error, Failure) else type(error).__name__)
    span.set_status(StatusCode.ERROR)
