"""What the Assistant writes to its log for each decision and outcome, and what it never writes."""

import json
from datetime import date
from typing import Any

import pytest
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from pydantic_ai.exceptions import UnexpectedModelBehavior

from assistant.decision import Blocked, Decision, IgnoreMessage, KitchenCommand, NotACommand, RecordOrder
from assistant.event import CloudEvent
from assistant.handled import Handled
from assistant.order_book import AppliedLine
from assistant.telemetry import log, telemetry
from assistant.telemetry.propagation import in_trace_of

TRACE_ID = "0af7651916cd43dd8448eb211c80319c"
SPAN_ID = "b7ad6b7169203331"
WORDS = "Lê Hương dặn ít cơm"
EVENT = CloudEvent.model_validate(
    {
        "specversion": "1.0",
        "id": "g8209/1765593000000_42",
        "source": "/channels/zalo/g8209",
        "type": "intake.zalo.message.v1",
        "traceparent": f"00-{TRACE_ID}-{SPAN_ID}-01",
        "data": {"text": WORDS, "sender": WORDS},
    }
)
INTENT = {"intent": "preorder", "intent_version": 1}
DAY = date(2026, 12, 22)


def logged(capsys: pytest.CaptureFixture[str], decision: Decision | Exception, handled: Handled) -> dict[str, Any]:
    log.start_log()
    with in_trace_of(EVENT.traceparent):
        log.event_handled(EVENT, INTENT, decision, handled)
    [line] = capsys.readouterr().out.splitlines()
    assert WORDS not in line
    fields: dict[str, Any] = json.loads(line)
    return fields


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_a_handled_event_is_one_json_line_with_its_key_outcome_and_trace(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a message saved as an order, when it is logged, then one JSON line holds its key, type, intent and version,
    status, decision, line and trace (order-intake 2.1, 5.3): protects the owner from an event nobody can find."""
    line = logged(
        capsys, RecordOrder("add", 2, DAY, note=WORDS), Handled("done", applied=AppliedLine("stored", DAY, 5, "add"))
    )

    assert line.pop("time").endswith("+00:00")
    assert line == {
        "level": "INFO",
        "event": "event_handled",
        "key": "g8209/1765593000000_42",
        "type": "intake.zalo.message.v1",
        "intent": "preorder",
        "intent_version": 1,
        "status": "done",
        "decision": {"kind": "record_order", "op": "add", "qty": 2, "date": "2026-12-22"},
        "line": {"result": "stored", "op": "add", "date": "2026-12-22", "total": 5},
        "trace_id": TRACE_ID,
        "span_id": SPAN_ID,
    }


def test_the_same_line_is_sent_to_the_collector(
    capsys: pytest.CaptureFixture[str], collector: dict[str, bytes]
) -> None:
    """Given a collector, when an event is logged, then its line arrives there too, with the same fields, level and
    trace, and no words: protects the owner from a log that is lost when the terminal closes, and customers' words
    (Q-SEC-4)."""
    with telemetry():
        line = logged(
            capsys,
            RecordOrder("add", 2, DAY, note=WORDS),
            Handled("done", applied=AppliedLine("stored", DAY, 5, "add")),
        )

    body = collector["/v1/logs"]
    assert WORDS.encode() not in body
    [sent] = [
        record
        for resource in ExportLogsServiceRequest.FromString(body).resource_logs
        for scope in resource.scope_logs
        for record in scope.log_records
    ]
    assert (sent.body.string_value, sent.severity_text) == ("event_handled", "INFO")
    assert (sent.trace_id.hex(), sent.span_id.hex()) == (TRACE_ID, SPAN_ID)
    [attribute] = sent.attributes
    assert attribute.key == "assistant"
    fields = {f.key: f.value for f in attribute.value.kvlist_value.values}
    assert fields.keys() == line.keys() - {"time", "level", "event", "trace_id", "span_id"}
    assert (fields["key"].string_value, fields["status"].string_value) == (EVENT.id, "done")


@pytest.mark.parametrize(
    ("decision", "fields"),
    [
        (RecordOrder("note", note=WORDS), {"kind": "record_order", "op": "note"}),
        (RecordOrder("add", 2, multiple_orders=True), {"op": "add", "qty": 2, "multiple_orders": True}),
        (IgnoreMessage("thanks"), {"kind": "ignore_message", "reason": "thanks"}),
        (KitchenCommand(WORDS, "total", 4), {"kind": "kitchen_command", "op": "total", "qty": 4}),
        (NotACommand("several"), {"kind": "not_a_command", "reason": "several"}),
        (Blocked("past day", DAY), {"kind": "blocked", "reason": "past day", "date": "2026-12-22"}),
        (UnexpectedModelBehavior(WORDS), {"kind": "no_usable_answer", "error": "UnexpectedModelBehavior"}),
    ],
)
def test_no_decision_puts_anyones_words_in_the_log(
    capsys: pytest.CaptureFixture[str], decision: Decision | Exception, fields: dict[str, Any]
) -> None:
    """Given each kind of decision, holding a customer's words wherever it can, when it is logged, then its labels and
    numbers are there and the words are not (voice-commands 8.2, Q-SEC-4): protects customers' names and notes from a
    terminal or a file."""
    assert logged(capsys, decision, Handled("done"))["decision"].items() >= fields.items()


# --- error conditions -------------------------------------------------------------------------------------------------


def test_an_event_that_failed_is_logged_by_its_key_and_the_kind_of_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Given an event that could not be handled, when it is logged, then the line is an error with its key and the
    error's type, never its message, which may quote the customer: protects the owner from a failure with no clue."""
    log.start_log()

    log.event_not_handled(EVENT, INTENT, RuntimeError(WORDS))

    out = capsys.readouterr().out
    assert WORDS not in out
    line = json.loads(out)
    assert (line["level"], line["event"], line["key"]) == ("ERROR", "event_not_handled", EVENT.id)
    assert (line["status"], line["error"]) == ("failed", "RuntimeError")


def test_a_line_with_no_trace_has_no_trace_id(capsys: pytest.CaptureFixture[str]) -> None:
    """Given no active trace, when a line is logged, then it names none: protects a search by trace from an id of
    zeros that many lines would share."""
    log.start_log()

    log.no_event()

    assert json.loads(capsys.readouterr().out).keys() == {"time", "level", "event"}
