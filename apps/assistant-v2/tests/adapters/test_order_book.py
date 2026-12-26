import json
from dataclasses import replace
from datetime import date, datetime
from typing import Any, Literal

import httpx2
import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from assistant.adapters.order_book import OrderBookClient, OrderBookError
from assistant.failures import Failure, InvalidEvent, Unavailable
from assistant.order_book import AppliedLine, OpenOrder, OrderLine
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


def order(op: str = "add", total: int = 2, change: int = 2) -> dict[str, Any]:
    """The `OrderWithLine` the Order API answers with."""
    line = {"op": op, "quantity": change}
    return {"id": "o1", "customer_id": "zalo:42", "delivery_date": "2026-12-23", "quantity": total, "line": line}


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

    assert applied == AppliedLine("stored", date(2026, 12, 23), 4, "add", order_id="o1", change=2)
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
    applied = FakeOrderApi(200, order()).client().add_line(LINE)

    assert applied == AppliedLine("replay", date(2026, 12, 23), 2, "add", order_id="o1", change=2)


def test_a_delete_counts_as_stored() -> None:
    """Given the order book deletes an order, which it answers with 200 as the order is gone from the list, when the
    line is added, then the answer is `stored`: protects the printed line from calling a first delete a replay."""
    applied = FakeOrderApi(200, order("delete", 0, -2)).client().add_line(replace(LINE, op="delete", quantity=None))

    assert applied == AppliedLine("stored", date(2026, 12, 23), 0, "delete", order_id="o1", change=-2)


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


@pytest.mark.parametrize("fallback", ["add", "note"])
def test_a_change_says_what_to_store_when_no_order_is_open(fallback: Literal["add", "note"]) -> None:
    """Given a change with a fallback, when it is added, then the request carries the fallback as `on_no_open_order`
    (order-ledger 10): protects a customer's change with no open order from being lost instead of kept as a note, and a
    chef's number for a new customer from opening no order."""
    api = FakeOrderApi(201, order(fallback))

    api.client().add_line(replace(LINE, op="set", on_no_open_order=fallback))

    assert (api.sent()["op"], api.sent()["on_no_open_order"]) == ("set", fallback)


def test_a_read_asks_for_the_customers_orders_as_they_stood_and_gets_their_days_and_totals() -> None:
    """Given the Order API answers two open orders, when the customer's open orders are read as of the message's time,
    then the request is a GET with the restaurant's key, the customer, the day and the time with its offset, and the
    answer gives each order's day, total and portion lines (order-ledger 11): protects against a read the Order API
    takes for another customer, another day or another moment, which would show the model someone else's order."""
    api = FakeOrderApi(
        200,
        {
            "orders": [
                {"id": "o1", "delivery_date": "2026-12-22", "quantity": 4, "portion_lines": 1},
                {"id": "o2", "delivery_date": "2026-12-24", "quantity": 0, "portion_lines": 0},
            ]
        },
    )

    orders = api.client().open_orders(
        "zalo:42", date(2026, 12, 22), datetime.fromisoformat("2026-12-22T09:30:00+07:00")
    )

    assert orders == [OpenOrder(date(2026, 12, 22), 4, 1), OpenOrder(date(2026, 12, 24), 0, 0)]
    (request,) = api.requests
    assert request.method == "GET"
    assert request.headers["x-api-key"] == API_KEY
    assert (request.url.scheme, request.url.host, request.url.path) == ("http", "supabase.test", "/functions/v1/orders")
    assert dict(request.url.params) == {
        "customer_id": "zalo:42",
        "from": "2026-12-22",
        "placed_before": "2026-12-22T09:30:00+07:00",
    }
    assert "placed_before=2026-12-22T09%3A30%3A00%2B07%3A00" in str(request.url)  # a raw + would arrive as a space


def test_the_read_carries_the_events_trace_in_its_own_span_without_the_customer(collector: dict[str, bytes]) -> None:
    """Given the event's trace is current, when the customer's open orders are read, then one client span joins that
    trace with the HTTP status, names no customer, and `traceparent` names that span: protects the read from being
    lost in the trace, and the customer's id from the trace (Q-SEC-4)."""
    api = FakeOrderApi(200, {"orders": []})
    trace_id = "1af7651916cd43dd8448eb211c80319c"

    with telemetry(), in_trace_of(f"00-{trace_id}-{EVENT_SPAN_ID}-01"):
        api.client().open_orders("zalo:42", date(2026, 12, 22), datetime.fromisoformat("2026-12-22T09:30:00+07:00"))

    found = ExportTraceServiceRequest.FromString(collector["/v1/traces"])
    [span] = [s for r in found.resource_spans for x in r.scope_spans for s in x.spans if s.trace_id.hex() == trace_id]
    attributes = {a.key: a.value for a in span.attributes}
    assert span.name == "GET /functions/v1/orders"
    assert attributes["http.response.status_code"].int_value == 200
    assert attributes["url.full"].string_value == f"{SUPABASE_URL}/functions/v1/orders"
    assert api.requests[0].headers["traceparent"] == f"00-{trace_id}-{span.span_id.hex()}-01"
    assert "zalo:42" not in str(span)


# --- error conditions -------------------------------------------------------------------------------------------------


# What each status means (docs/specs/order-assistant/2.design-worker-failures.md, 5).
REFUSALS = [(s, Unavailable) for s in (401, 403, 429, 502, 503, 504)]
REFUSALS += [(400, InvalidEvent), (422, InvalidEvent), (500, OrderBookError)]


@pytest.mark.parametrize(("status", "failure"), REFUSALS)
def test_a_read_the_order_api_refuses_raises_with_the_status_only(status: int, failure: type[Failure]) -> None:
    """Given the Order API refuses the read, or fails, when the customer's open orders are read, then it raises
    the failure the status means, and not the body: protects the model from reading a message as if the customer
    had no order, and the log from the customer's id."""
    with pytest.raises(failure, match=rf"^order book: HTTP {status}$"):
        FakeOrderApi(status, problem(status)).client().open_orders(
            "zalo:42", date(2026, 12, 22), datetime.fromisoformat("2026-12-22T09:30:00+07:00")
        )


def test_a_key_used_with_other_content_is_a_conflict() -> None:
    """Given the Order API answers 409 idempotency_conflict, when a line is added, then the answer is a conflict and
    nothing is raised (preorder 6.7): protects the queue from an event that would stop every later run."""
    assert FakeOrderApi(409, problem(409, "idempotency_conflict")).client().add_line(LINE) == AppliedLine("conflict")


def test_a_change_with_no_open_order_is_not_applied() -> None:
    """Given the Order API answers 409 no_open_order, when a line is added, then the answer is "not applied" (preorder
    4.9): protects the queue from the shop's own change, which has no fallback, stopping every later run."""
    assert FakeOrderApi(409, problem(409, "no_open_order")).client().add_line(LINE) == AppliedLine("not applied")


@pytest.mark.parametrize(("status", "failure"), [*REFUSALS, (409, OrderBookError)])
def test_any_other_answer_raises_with_the_status_only(status: int, failure: type[Failure]) -> None:
    """Given the Order API refuses the line, or fails, when a line is added, then it raises the failure the status
    means, and not the body: protects the event from being acked when its line was not saved, and the log
    from the customer's words."""
    with pytest.raises(failure, match=rf"^order book: HTTP {status}$"):
        FakeOrderApi(status, problem(status)).client().add_line(LINE)


@pytest.mark.parametrize("error", [httpx2.ConnectError, httpx2.ReadError, httpx2.ReadTimeout])
def test_an_order_api_that_gives_no_answer_is_unavailable(
    error: type[httpx2.TransportError], collector: dict[str, bytes]
) -> None:
    """Given a connection that is refused, dropped or too slow, when a line is added, then it is Unavailable, and
    neither the failure nor the span holds the library's message: protects the line from being given up in an outage,
    and the trace from a customer's words (Q-SEC-4)."""

    def fail(request: httpx2.Request) -> httpx2.Response:
        raise error(TEXT)

    client = OrderBookClient(SUPABASE_URL, API_KEY, http=httpx2.Client(transport=httpx2.MockTransport(fail)))

    with telemetry(), pytest.raises(Unavailable, match=rf"^order book: {error.__name__}$"):
        client.add_line(LINE)

    assert f"order book: {error.__name__}".encode() in collector["/v1/traces"]
    assert TEXT.encode() not in collector["/v1/traces"]


@pytest.mark.parametrize(
    "body",
    [{"orders": [{"delivery_date": "22/12", "quantity": 4, "portion_lines": 1}]}, {"orders": [{"id": "o1"}]}, {}],
    ids=["bad day", "missing fields", "no orders"],
)
def test_a_read_answered_with_something_else_raises_an_order_book_error(body: dict[str, Any]) -> None:
    """Given the Order API answers 200 with a body that is not OpenOrders, when the customer's open orders are read,
    then it raises OrderBookError, not ValueError: protects the message from being removed as "no usable answer" with
    no line saved, since the worker removes an event whose turn raises ValueError."""
    with pytest.raises(OrderBookError, match="not OpenOrders"):
        FakeOrderApi(200, body).client().open_orders(
            "zalo:42", date(2026, 12, 22), datetime.fromisoformat("2026-12-22T09:30:00+07:00")
        )


# --- the check of assistant.dependencies ------------------------------------------------------------------------------


def test_the_check_reads_and_never_writes() -> None:
    """Given an order book that works, when it is checked, then one read with the key is sent, as the contract asks for
    it: protects the board from an order that a check made."""
    api = FakeOrderApi(200, {"orders": []})

    api.client().check()

    [request] = api.requests
    assert (request.method, request.url.path) == ("GET", "/functions/v1/orders")
    assert request.headers["x-api-key"] == API_KEY
    assert set(request.url.params) == {"customer_id", "from"}


@pytest.mark.parametrize("status", [401, 404, 500, 503])
def test_the_check_of_an_order_book_that_fails_gives_the_status_only(status: int) -> None:
    """Given an order book that refuses the key, is not deployed or is down, when it is checked, then the reason is the
    status and quotes nothing: protects the owner from guessing, and the log from what the answer says."""
    with pytest.raises(Failure) as raised:
        FakeOrderApi(status, problem(status)).client().check()

    assert raised.value.reason == f"order book: HTTP {status}"
