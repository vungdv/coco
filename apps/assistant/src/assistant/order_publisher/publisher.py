"""OrderPublisher: append one line to the customer's order through the Supabase `orders` Edge Function (spec §2.3,
FR-9, spec v2 §4.4).

POST {SUPABASE_URL}/functions/v1/orders with `x-api-key`. Each message is one immutable line (`op` = add, reduce, set
cancel or note), idempotent on (source, external_id), and external_id is the Zalo message key: a retry with the same
content is answered 200 and never duplicates a line. `delivered` is never sent. `placed_at` is the Zalo message
time. `customer_id` is `zalo:<Zalo user id>` when the sender's id is known. The API key and the message text are
never logged.

409 answers carry a Problem Details `error`: `no_open_order` (a change with nothing open to change, nothing stored)
becomes OrderNotApplied; `idempotency_conflict` (the key was stored with other content) is a permanent failure.

One call, one result: the caller (the Order Assistant) decides what happens next, with its retry policy.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

import requests

from assistant.events import (
    FailureKind,
    Op,
    Order,
    OrderNotApplied,
    OrderPublished,
    PublishFailed,
    PublishResult,
)
from assistant.shared.timeouts import connect_and_read

log = logging.getLogger(__name__)

SOURCE = "zalo"
MESSAGE_MAX_CHARS = 2000
PERMANENT_STATUSES = frozenset({400, 405, 422})
NO_OPEN_ORDER = "no_open_order"


@dataclass(frozen=True)
class PublisherConfig:
    supabase_url: str
    api_key: str = field(repr=False)
    timeout_seconds: float = 30.0

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> PublisherConfig:
        e = os.environ if env is None else env
        missing = [k for k in ("SUPABASE_URL", "SUPABASE_API_KEY") if not e.get(k)]
        if missing:
            raise ValueError(f"{', '.join(missing)} required")
        return cls(
            supabase_url=e["SUPABASE_URL"].rstrip("/"),
            api_key=e["SUPABASE_API_KEY"],
            timeout_seconds=float(e.get("PUBLISH_TIMEOUT_SECONDS", "30")),
        )


def build_payload(order: Order) -> dict:
    payload: dict[str, object] = {
        "source": order.source,
        "external_id": order.key,
        "op": order.op.value,
        "customer_name": order.who,  # sent on every line: the latest name is shown, and it identifies a customer
        "delivery_date": order.date,
        "message": order.message[:MESSAGE_MAX_CHARS],
        # the message time, not the publish time: a backfilled or retried order keeps when it was placed
        "placed_at": order.placed_at.isoformat(timespec="seconds"),
    }
    if order.op not in (Op.CANCEL, Op.DELETE, Op.NOTE):  # the backend rejects a quantity on these
        payload["quantity"] = order.qty
    if order.op is Op.NOTE and order.opens_order:  # order-ledger 4.4: with nothing open, the note opens the order
        payload["note_opens_order"] = True
    if order.on_no_open_order:  # order-ledger 10: the ledger decides inside the one write
        payload["on_no_open_order"] = order.on_no_open_order.value
    if order.customer_id:
        # the stable customer id: the backend keys the customer by it, so a renamed customer keeps one order
        payload["customer_id"] = order.customer_id
    return payload


def classify(key: str, status: int, error: str | None = None) -> PublishResult:
    """Map an HTTP status (and a 409's Problem Details `error`) to the result event (spec §2.3, spec v2 §4.4).

    Nothing here is PER_MESSAGE.
    """
    if status in (200, 201):
        return OrderPublished(key)
    if status == 409:
        if error == NO_OPEN_ORDER:
            return OrderNotApplied(key, NO_OPEN_ORDER)
        return PublishFailed(key, FailureKind.PERMANENT, status, error or "conflict")
    if status in PERMANENT_STATUSES:
        return PublishFailed(key, FailureKind.PERMANENT, status, "rejected")
    if status in (401, 403):
        return PublishFailed(key, FailureKind.SYSTEMIC, status, "unauthorized")
    if status in (404, 408, 429) or status >= 500:
        # 404: the function is not deployed or the URL is wrong, so every message would fail the same way.
        return PublishFailed(key, FailureKind.SYSTEMIC, status, "unavailable")
    return PublishFailed(key, FailureKind.PERMANENT, status, "unexpected status")


def _body(resp: requests.Response) -> dict | None:
    try:
        body = resp.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


_ERROR_CODE = frozenset({NO_OPEN_ORDER, "idempotency_conflict"})


def _problem_error(resp: requests.Response) -> str | None:
    """The `error` code of a Problem Details body, only when it is a known code (it goes to the log)."""
    try:
        body = resp.json()
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    return error if error in _ERROR_CODE else None


def check_order_api(config: PublisherConfig, timeout: float) -> str | None:
    """What is wrong, or None when the Order API is deployed and answers. A `GET` can never write an order: the API
    refuses it with 405, before it reads the key."""
    try:
        status = requests.get(f"{config.supabase_url}/functions/v1/orders", timeout=timeout).status_code
    except requests.RequestException as exc:
        return type(exc).__name__
    return None if status == 405 else f"HTTP {status}"


class SupabaseOrderPublisher:
    def __init__(self, config: PublisherConfig, *, session: requests.Session | None = None) -> None:
        self._cfg = config
        self._http = session or requests.Session()

    def publish_now(
        self, order: Order, traceparent: str | None = None, *, timeout: float | None = None
    ) -> PublishResult:
        """`timeout` caps this call below the configured one (a voice command's time left)."""
        limit = self._cfg.timeout_seconds if timeout is None else min(self._cfg.timeout_seconds, timeout)
        headers = {"x-api-key": self._cfg.api_key}
        trace = ""
        if traceparent:
            headers["traceparent"] = traceparent
            trace = f" trace_id={traceparent.split('-')[1]}"
        try:
            resp = self._http.post(
                f"{self._cfg.supabase_url}/functions/v1/orders",
                json=build_payload(order),
                headers=headers,
                timeout=connect_and_read(limit),
            )
        except requests.RequestException as exc:
            log.warning("order_publish_unreachable key=%s error_type=%s%s", order.key, type(exc).__name__, trace)
            return PublishFailed(order.key, FailureKind.SYSTEMIC, None, type(exc).__name__)
        event = classify(order.key, resp.status_code, _problem_error(resp) if resp.status_code == 409 else None)
        op = order.op.value
        if isinstance(event, OrderPublished):
            log.info("order_published key=%s op=%s status=%d%s", order.key, op, resp.status_code, trace)
            event = OrderPublished(order.key, _body(resp))
        elif isinstance(event, OrderNotApplied):
            log.warning(
                "order_not_applied key=%s op=%s date=%s reason=%s%s", order.key, op, order.date, event.reason, trace
            )
        else:
            log.warning(
                "order_publish_failed key=%s op=%s status=%d kind=%s reason=%s%s",
                order.key,
                op,
                resp.status_code,
                event.kind,
                event.reason,
                trace,
            )
        return event
