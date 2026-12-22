import json
from datetime import date, datetime
from typing import Any

import httpx2
import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from assistant.adapters.order_book import OrderBookClient, OrderBookError
from assistant.order_book import AppliedLine, OrderLine
from assistant.telemetry import telemetry
from assistant.telemetry.propagation import in_trace_of

API_KEY = "test-key"
SUPABASE_URL = "http://supabase.test"
TRACE_ID = "0af7651916cd43dd8448eb211c80319c"
EVENT_SPAN_ID = "b7ad6b7169203331"
TRACEPARENT = f"00-{TRACE_ID}-{EVENT_SPAN_ID}-01"
TEXT = "mai cho chị 2 phần"
LINE = OrderLine(
    source="zalo",
    external_id="g1/m1",
    op="add",
    customer_name="Mai",
    delivery_date=date(2026, 12, 23),
    placed_at=datetime.fromisoformat("2026-12-22T09:30:00+07:00"),
    message=TEXT,
    quantity=2,
    customer_id="zalo:42",
)


def order(op: str = "add", total: int = 2) -> dict[str, Any]:
    """The `OrderWithLine` the Order API answers with."""
    return {"id": "o1", "customer_id": "zalo:42", "delivery_date": "2026-12-23", "quantity": total, "line": {"op": op}}


class FakeOrderApi:
    """A stand-in for the Order API (supabase/functions/orders/openapi.yaml): it answers every request with one
    response and keeps the requests."""

    def __init__(self, status: int, body: dict[str, Any]) -> None:
        self.requests: list[httpx2.Request] = []
        self._answer = (status, body)

    def client(self) -> OrderBookClient:
        http = httpx2.Client(transport=httpx2.MockTransport(self._handle))
        return OrderBookClient(f"{SUPABASE_URL}/", API_KEY, http=http)

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        status, body = self._answer
        return httpx2.Response(status, json=body)

    def sent(self) -> dict[str, Any]:
        return json.loads(self.requests[-1].content)


def problem(status: int, error: str | None = None) -> dict[str, Any]:
    """A Problem Details body (RFC 9457) that quotes the customer's words, as a validation error may."""
    body: dict[str, Any] = {"type": "about:blank", "title": "Error", "status": status, "detail": TEXT}
    return body | ({"error": error} if error else {})


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_a_line_is_posted_with_the_restaurants_key_and_its_order_comes_back() -> None:
    """Given the Order API stores the line, when it is added, then the request is a POST to the Order API with the
    restaurant's key and the line's fields, and the answer gives the order's day, total and op stored: protects
    against a line the order book reads differently from what the Assistant decided."""
    api = FakeOrderApi(201, order(total=4))

    applied = api.client().add_line(LINE)

    assert applied == AppliedLine("stored", date(2026, 12, 23), 4, "add")
    assert str(api.requests[0].url) == f"{SUPABASE_URL}/functions/v1/orders"
    assert api.requests[0].method == "POST"
    assert api.requests[0].headers["x-api-key"] == API_KEY
    assert api.sent() == {
        "source": "zalo",
        "external_id": "g1/m1",
        "op": "add",
        "customer_name": "Mai",
        "delivery_date": "2026-12-23",
        "placed_at": "2026-12-22T09:30:00+07:00",
        "message": TEXT,
        "quantity": 2,
        "customer_id": "zalo:42",
    }


def test_a_replay_gives_back_the_stored_order() -> None:
    """Given a line the order book already stored (200), when it is added again, then the answer is a replay with the
    stored order: protects a message read again from counting as a failure."""
    assert FakeOrderApi(200, order()).client().add_line(LINE) == AppliedLine("replay", date(2026, 12, 23), 2, "add")


def test_the_order_book_call_carries_the_events_trace_in_its_own_span(collector: dict[str, bytes]) -> None:
    """Given the event's trace is current, when a line is added, then one client span joins that trace with the HTTP
    status and none of the line's words, and `traceparent` names that span: protects the trace from a call to the
    order book that cannot be found, and the trace from the customer's words (Q-SEC-4)."""
    api = FakeOrderApi(201, order())

    with telemetry(), in_trace_of(TRACEPARENT):
        api.client().add_line(LINE)

    found = ExportTraceServiceRequest.FromString(collector["/v1/traces"])
    # Spans of earlier tests in this process may come in the same export: only this trace's count.
    [span] = [s for r in found.resource_spans for x in r.scope_spans for s in x.spans if s.trace_id.hex() == TRACE_ID]
    attributes = {a.key: a.value for a in span.attributes}
    assert span.name == "POST /functions/v1/orders"
    assert (span.trace_id.hex(), span.parent_span_id.hex()) == (TRACE_ID, EVENT_SPAN_ID)
    assert attributes["http.response.status_code"].int_value == 201
    assert api.requests[0].headers["traceparent"] == f"00-{TRACE_ID}-{span.span_id.hex()}-01"
    assert "Mai" not in str(span) and "phần" not in str(span)


def test_a_field_the_line_leaves_empty_is_not_sent() -> None:
    """Given a customer's note with no customer id, when it is added, then it is sent with no quantity and no customer
    id, and asks to open the order: protects against a quantity on a note, which the Order API refuses."""
    api = FakeOrderApi(201, order("note", 0))
    note = OrderLine(**(vars(LINE) | {"op": "note", "quantity": None, "customer_id": None, "note_opens_order": True}))

    api.client().add_line(note)

    assert {"quantity", "customer_id", "on_no_open_order"}.isdisjoint(api.sent())
    assert api.sent()["note_opens_order"] is True


# --- error conditions -------------------------------------------------------------------------------------------------


def test_a_key_used_with_other_content_is_a_conflict() -> None:
    """Given the Order API answers 409 idempotency_conflict, when a line is added, then the answer is a conflict and
    nothing is raised (preorder 6.7): protects the queue from an event that would stop every later run."""
    assert FakeOrderApi(409, problem(409, "idempotency_conflict")).client().add_line(LINE) == AppliedLine("conflict")


def test_a_change_with_no_open_order_is_not_applied() -> None:
    """Given the Order API answers 409 no_open_order, when a line is added, then the answer is "not applied" (preorder
    4.9): protects the queue from the shop's own change, which has no fallback, stopping every later run."""
    assert FakeOrderApi(409, problem(409, "no_open_order")).client().add_line(LINE) == AppliedLine("not applied")


@pytest.mark.parametrize(("status", "error"), [(422, "validation_failed"), (401, None), (500, None), (409, None)])
def test_any_other_answer_raises_with_the_status_only(status: int, error: str | None) -> None:
    """Given the Order API refuses the line, or fails, when a line is added, then it raises with the status and not the
    body: protects the event from being acked when its line was not saved, and the log from the customer's words."""
    with pytest.raises(OrderBookError, match=rf"^order book: HTTP {status}$"):
        FakeOrderApi(status, problem(status, error)).client().add_line(LINE)
