"""The Assistant's log: one JSON object per line on stdout, and the same line over OTLP, by default to the stack in
local/obs. Both carry the active trace's `trace_id` and `span_id`.

It never holds a message, a transcript, a note or a name (Q-SEC-4). So the fields of a decision are named here one by
one: a field added to a decision stays out of the log until someone adds it here."""

import datetime as dt
import json
import logging
import sys
from typing import Any

from opentelemetry import trace
from opentelemetry.instrumentation.logging.handler import LoggingHandler

from assistant.decision import Blocked, Decision, IgnoreMessage, KitchenCommand, NotACommand, RecordOrder
from assistant.event import CloudEvent
from assistant.failures import Failure, Unavailable
from assistant.handled import Handled

# Only the Assistant's own logger writes here. A library's may not: an HTTP client logs addresses, and the address of a
# read names the customer.
_logger = logging.getLogger("assistant")


class _JsonLine(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {
            "time": dt.datetime.fromtimestamp(record.created, dt.UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "event": record.getMessage(),
            **getattr(record, "assistant", {}),
        }
        span = trace.get_current_span().get_span_context()
        if span.is_valid:
            line |= {"trace_id": f"{span.trace_id:032x}", "span_id": f"{span.span_id:016x}"}
        return json.dumps(line, ensure_ascii=False)


def start_log() -> None:
    """Write each line to stdout and send it over OTLP. A line is sent once `telemetry()` has set the provider up, and
    never with `OTEL_SDK_DISABLED=true`."""
    stdout = logging.StreamHandler(sys.stdout)
    stdout.setFormatter(_JsonLine())
    _logger.handlers[:] = [stdout, LoggingHandler()]
    _logger.setLevel(logging.INFO)
    _logger.propagate = False


def no_event() -> None:
    _logger.info("no_event")


def take_failed(error: Exception) -> None:
    """The queue could not be asked for an event."""
    _logger.warning("take_failed", extra={"assistant": _error(error)})


def settle_failed(event: CloudEvent, error: Exception) -> None:
    """The queue did not remove the event, or take it back. It is asked again only while it is unavailable."""
    _logger.warning("settle_failed", extra={"assistant": {"key": event.id, "type": event.type, **_error(error)}})


def event_handled(
    event: CloudEvent, intent: dict[str, Any], decision: Decision | Exception | None, handled: Handled
) -> None:
    """One line for each event that was handled (order-intake 2.1, 2.2, 5.3). `decision` is the error when the agent
    gave no usable answer, and None when it was not asked: the event came too late."""
    applied = handled.applied
    line = None
    if applied:
        line = _present(result=applied.result, op=applied.op, date=applied.delivery_date, total=applied.total)
    fields = _present(
        **_event(event, intent),
        status=handled.status,
        reason=handled.reason,
        decision=_decision(decision) if decision else None,
        line=line,
        answered=handled.answered,
    )
    level = logging.INFO if handled.status in ("done", "skipped", "not_an_order") else logging.WARNING
    _logger.log(level, "event_handled", extra={"assistant": fields})


def event_not_handled(event: CloudEvent, intent: dict[str, Any], error: Exception) -> None:
    """The event goes back to the queue and is tried again. An outage is a warning; any other error
    may need a person."""
    fields = {**_event(event, intent), "status": "failed", **_error(error)}
    level = logging.WARNING if isinstance(error, Unavailable) else logging.ERROR
    _logger.log(level, "event_not_handled", extra={"assistant": fields})


def _event(event: CloudEvent, intent: dict[str, Any]) -> dict[str, Any]:
    return {"key": event.id, "type": event.type, **intent}


def _error(error: Exception) -> dict[str, Any]:
    """The error's type, and the reason of a failure the Assistant made itself. Never another error's message, which may
    quote a customer's words."""
    return _present(error=type(error).__name__, reason=error.reason if isinstance(error, Failure) else None)


def _decision(decision: Decision | Exception) -> dict[str, Any]:
    match decision:
        case Exception():
            return {"kind": "no_usable_answer", "error": type(decision).__name__}
        case RecordOrder(op=op, qty=qty, date=date, multiple_orders=several):
            return _present(kind="record_order", op=op, qty=qty, date=date, multiple_orders=several or None)
        case IgnoreMessage(reason=reason):
            return {"kind": "ignore_message", "reason": reason}
        case KitchenCommand(op=voice_op, qty=qty):
            return _present(kind="kitchen_command", op=voice_op, qty=qty)
        case NotACommand(reason=reason):
            return {"kind": "not_a_command", "reason": reason}
        case Blocked(reason=reason, date=date):
            return _present(kind="blocked", reason=reason, date=date)


def _present(**fields: Any) -> dict[str, Any]:
    """The fields that have a value, with a day as text."""
    return {k: v.isoformat() if isinstance(v, dt.date) else v for k, v in fields.items() if v is not None}
