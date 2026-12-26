"""The order book in Supabase, reached through the Order API: an Edge Function that checks the restaurant's API key
(supabase/functions/orders/openapi.yaml). Every line goes to, and every read is of, the key's restaurant. It implements
the port in assistant.order_book.

Each call is one span, with the HTTP status, that carries the trace on to the Order API in `traceparent` (W3C Trace
Context). Neither the span nor an error ever holds the message, the name or the note (Q-SEC-4)."""

import datetime as dt
from typing import Any, Self

import httpx2
from opentelemetry import trace
from opentelemetry.metrics import Meter
from opentelemetry.trace import SpanKind, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from assistant.adapters.http import (
    CHECK_TIMEOUT_SECONDS,
    NO_METER,
    TIMEOUT_SECONDS,
    UNAVAILABLE,
    TimedHttp,
    no_answer_is_unavailable,
)
from assistant.failures import Failure, InvalidEvent, Unavailable
from assistant.order_book import AppliedLine, OpenOrder, OrderLine

PATH = "/functions/v1/orders"

_tracer = trace.get_tracer(__name__)


class OrderBookClient:
    def __init__(
        self, supabase_url: str, api_key: str, *, http: httpx2.Client | None = None, meter: Meter = NO_METER
    ) -> None:
        self._untimed = http or httpx2.Client(timeout=TIMEOUT_SECONDS)
        self._http = TimedHttp(self._untimed, meter)
        self._url = f"{supabase_url.rstrip('/')}{PATH}"
        self._api_key = api_key

    def add_line(self, line: OrderLine) -> AppliedLine:
        return applied(self._call("POST", json=body(line)))

    def open_orders(self, customer_id: str, from_day: dt.date, as_of: dt.datetime) -> list[OpenOrder]:
        return listed(self._call("GET", params=query(customer_id, from_day, as_of)))

    def check(self) -> None:
        """Read the open orders of a customer who does not exist (assistant.dependencies), which changes no order. The
        answer also proves the API key, and that the database answers. It is no work on an event, so it has no span,
        and is not timed with the calls that are."""
        with no_answer_is_unavailable("order book", "order_book"):
            r = self._untimed.get(
                self._url,
                params={"customer_id": "health-check", "from": "2000-01-01"},
                headers={"x-api-key": self._api_key},
                timeout=CHECK_TIMEOUT_SECONDS,
            )
        listed(r)

    def _call(self, method: str, **request: Any) -> httpx2.Response:
        # The names of the OpenTelemetry semantic conventions for an HTTP client span. `url.full` has no query: the
        # query names the customer.
        with _tracer.start_as_current_span(f"{method} {PATH}", kind=SpanKind.CLIENT, record_exception=False) as span:
            span.set_attributes({"http.request.method": method, "url.template": PATH, "url.full": self._url})
            headers = {"x-api-key": self._api_key}
            TraceContextTextMapPropagator().inject(headers)  # this span is the Order API's parent
            try:
                with no_answer_is_unavailable("order book", "order_book"):
                    r = self._http.request(method, self._url, template=PATH, headers=headers, **request)
            except Unavailable as error:
                span.set_attribute("error.type", error.reason)
                raise
            span.set_attribute("http.response.status_code", r.status_code)
            if r.status_code >= 400:
                span.set_attribute("error.type", str(r.status_code))
                span.set_status(StatusCode.ERROR)
            return r

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def body(line: OrderLine) -> dict[str, Any]:
    """The `LineRequest` for a line. A field the line leaves empty is left out, as the contract's defaults say."""
    request: dict[str, Any] = {
        "source": line.source,
        "external_id": line.external_id,
        "op": line.op,
        "customer_name": line.customer_name,
        "delivery_date": line.delivery_date.isoformat(),
        "placed_at": line.placed_at.isoformat(),
        "message": line.message,
    }
    optional = {
        "quantity": line.quantity,
        "customer_id": line.customer_id,
        "note_opens_order": line.note_opens_order or None,
        "on_no_open_order": line.on_no_open_order,
    }
    return request | {k: v for k, v in optional.items() if v is not None}


def applied(r: httpx2.Response) -> AppliedLine:
    """What the order book did, from its answer. Raises for any answer but those the port names."""
    if r.status_code in (200, 201):
        order = r.json()
        line = order["line"]
        # A delete always answers 200, so its first time cannot be told from a replay: it counts as stored.
        replay = r.status_code == 200 and line["op"] != "delete"
        return AppliedLine(
            "replay" if replay else "stored",
            dt.date.fromisoformat(order["delivery_date"]),
            int(order["quantity"]),
            str(line["op"]),
            order_id=str(order["id"]),
            change=int(line["quantity"]),
        )
    if r.status_code == 409:
        match _problem_error(r):
            case "idempotency_conflict":
                return AppliedLine("conflict")
            case "no_open_order":
                return AppliedLine("not applied")
    raise _refusal(r)


def query(customer_id: str, from_day: dt.date, as_of: dt.datetime) -> dict[str, str]:
    """The query of a read (order-ledger 11): `placed_before` keeps its offset, which the client percent-encodes."""
    return {"customer_id": customer_id, "from": from_day.isoformat(), "placed_before": as_of.isoformat()}


def listed(r: httpx2.Response) -> list[OpenOrder]:
    """The open orders, from the answer to a read. Raises for any answer but 200. A 200 it cannot read raises
    OrderBookError: the turn runs the read, and a ValueError there would count as no usable answer and remove the
    message."""
    if r.status_code != 200:
        raise _refusal(r)
    try:
        return [
            OpenOrder(dt.date.fromisoformat(o["delivery_date"]), int(o["quantity"]), int(o["portion_lines"]))
            for o in r.json()["orders"]
        ]
    except (ValueError, KeyError, TypeError):
        raise OrderBookError("order book: an answer that is not OpenOrders", "order_book.unreadable_answer") from None


def _refusal(r: httpx2.Response) -> Failure:
    """The failure an answer means. Only the status: the Problem Details body may quote the line, and the line holds a
    customer's words."""
    reason, error_type = f"order book: HTTP {r.status_code}", f"order_book.http_{r.status_code}"
    if r.status_code in UNAVAILABLE:
        return Unavailable(reason, error_type)
    if r.status_code in (400, 422):  # the Order API checks only the request, so the same line is refused each time
        return InvalidEvent(reason, error_type)
    return OrderBookError(reason, error_type)


def _problem_error(r: httpx2.Response) -> object:
    try:
        problem = r.json()
    except ValueError:
        return None
    return problem.get("error") if isinstance(problem, dict) else None


class OrderBookError(Failure):
    """The Order API did not take the line or answer the read, and nothing says whose fault it is, such as a `500`."""
