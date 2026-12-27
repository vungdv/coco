"""The status of the span around one event: whether the trace of a message says that it was handled."""

import threading

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.trace.v1.trace_pb2 import Span, Status
from pydantic_ai.messages import ModelResponse
from pydantic_ai.models.function import FunctionModel

from assistant import worker
from assistant.event import CloudEvent
from assistant.failures import Unavailable
from assistant.handled import Handled
from assistant.handled import Status as HandledStatus
from assistant.preorder import ZALO_MESSAGE_V1
from assistant.telemetry import telemetry
from tests.fake_order_book import FakeOrderBook
from tests.test_worker import ORDER, UNKNOWN, ZALO, FakeHandler, FakeQueue


class StopAfterOneEvent(FakeQueue):
    def __init__(self, stop: threading.Event, *events: CloudEvent) -> None:
        super().__init__(*events)
        self._stop = stop

    def _call(self, name: str) -> None:
        super()._call(name)
        if name in ("ack", "release"):
            self._stop.set()


def spans_of(collector: dict[str, bytes], event: CloudEvent, handler: FakeHandler) -> dict[str, Span]:
    """Handle the event once, and give the spans the collector received, by name."""
    stop = threading.Event()
    model = FunctionModel(lambda messages, info: ModelResponse(parts=[ORDER]))
    with telemetry():
        worker.run(StopAfterOneEvent(stop, event), model, FakeOrderBook(), {ZALO_MESSAGE_V1: handler}, stop)
    found = ExportTraceServiceRequest.FromString(collector["/v1/traces"])
    return {s.name: s for r in found.resource_spans for scope in r.scope_spans for s in scope.spans}


def test_a_message_handled_successfully_has_the_status_ok_in_its_trace(collector: dict[str, bytes]) -> None:
    """Given a Zalo message with a trace, when it becomes an order, then one span with the status OK holds the turn and
    joins the message's trace: protects the owner from a trace that does not say whether the message was handled."""
    found = spans_of(collector, ZALO, FakeHandler(channel="zalo"))

    span = found["process inbox.zalo"]
    assert span.status.code == Status.STATUS_CODE_OK
    assert span.kind == Span.SPAN_KIND_CONSUMER
    assert ZALO.traceparent is not None
    assert [span.trace_id.hex(), span.parent_span_id.hex()] == ZALO.traceparent.split("-")[1:3]
    assert found["turn"].parent_span_id == span.span_id


@pytest.mark.parametrize("status", ["skipped", "not_an_order"])
def test_a_message_that_rightly_makes_no_order_is_ok_too(collector: dict[str, bytes], status: HandledStatus) -> None:
    """Given a message that is no order, when it is handled, then its status is OK: protects against small talk that
    looks like a problem."""
    found = spans_of(collector, ZALO, FakeHandler(Handled(status), channel="zalo"))

    assert found["process inbox.zalo"].status.code == Status.STATUS_CODE_OK


@pytest.mark.parametrize("status", ["not_applied", "failed"])
def test_a_message_whose_order_was_not_saved_is_not_ok(collector: dict[str, bytes], status: HandledStatus) -> None:
    """Given a message whose order could not be saved, when it is settled, then its status is not OK, though the turn
    worked: protects against a lost order that looks handled."""
    found = spans_of(collector, ZALO, FakeHandler(Handled(status), channel="zalo"))

    assert found["process inbox.zalo"].status.code == Status.STATUS_CODE_UNSET


def test_an_event_of_an_unknown_type_is_not_ok(collector: dict[str, bytes]) -> None:
    """Given an event of a type the Assistant does not read, when it is removed, then its status is not OK and no inbox
    is named: protects against an input nobody read that looks handled."""
    span = spans_of(collector, UNKNOWN, FakeHandler(channel="zalo"))["process"]

    assert span.status.code == Status.STATUS_CODE_UNSET
    assert "messaging.destination.name" not in {a.key for a in span.attributes}


@pytest.mark.parametrize(
    ("error", "error_type"),
    [
        (Unavailable("order book: HTTP 503", "order_book.http_503"), "order_book.http_503"),
        (RuntimeError("Mai nhớ để ít cơm"), "RuntimeError"),
    ],
)
def test_a_try_that_breaks_is_an_error_without_its_message(
    collector: dict[str, bytes], error: Exception, error_type: str
) -> None:
    """Given an order book that fails, when the message goes back to the queue, then its status is an error with a fixed
    label and nothing of the error's text: protects customers' words (Q-SEC-4), and the search for failed tries."""
    span = spans_of(collector, ZALO, FakeHandler(channel="zalo", errors=[error]))["process inbox.zalo"]

    assert (span.status.code, span.status.message) == (Status.STATUS_CODE_ERROR, "")
    assert {a.key: a.value.string_value for a in span.attributes}["error.type"] == error_type
    assert not span.events
    assert str(error).encode() not in collector["/v1/traces"]
