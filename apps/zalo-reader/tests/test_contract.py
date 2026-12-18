"""Every event the reader publishes against the published JSON Schemas, and every example against its schema
(ADR-0027, order-intake 2.design.md "Envelope")."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from zalo_reader.events import VN_TZ, Message, ReaderState, ReaderStatus
from zalo_reader.trace_context import new_traceparent
from zalo_reader.wire import conversation_key, message_event, state_event

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"


def validator(name: str) -> Draft202012Validator:
    schema = json.loads((CONTRACTS / f"{name}.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


MESSAGE = validator("intake.zalo.message.v1")
STATE = validator("intake.zalo.reader-state.v1")


def msg(**kw) -> Message:
    base = {
        "key": "g8209/1765593000000_42",
        "chat": "Bếp",
        "sender": "Mai",
        "is_self": False,
        "text": "mai 2 phần",
        "sent_at": datetime(2026, 12, 13, 9, 30, tzinfo=VN_TZ),
        "sender_id": "42",
    }
    return Message(**(base | kw))


@pytest.mark.parametrize("m", [msg(), msg(sender_id="", is_self=True), msg(key="a%2Fb/1_2", text="ít cơm")])
def test_given_a_message_then_its_event_is_valid_by_the_schema(m):
    """Risk: the reader publishes an event the Assistant's reading, built from the same file, cannot take."""
    MESSAGE.validate(message_event(m, new_traceparent()))


@pytest.mark.parametrize("status", list(ReaderStatus))
@pytest.mark.parametrize("fatal", [False, True])
def test_given_any_reader_state_then_its_event_is_valid_by_the_schema(status, fatal):
    STATE.validate(state_event(ReaderState(status, fatal=fatal), new_traceparent()))


@pytest.mark.parametrize(
    "name, v",
    [
        ("message", MESSAGE),
        ("message-own", MESSAGE),
        ("reader-state-ready", STATE),
        ("reader-state-browser-failed", STATE),
    ],
)
def test_given_an_example_then_it_is_valid_by_its_schema(name, v):
    v.validate(json.loads((CONTRACTS / "examples" / f"{name}.json").read_text()))


def test_given_a_message_then_the_event_carries_the_zalo_attributes_and_never_the_title():
    """Risk: a renamed group changes the source, or its title (with names in it) reaches the queue."""
    e = message_event(msg(key="g 1/a?b/1765593000000_42"), "00-" + "1" * 32 + "-" + "2" * 16 + "-01")
    assert e["source"] == "/channels/zalo/g%201%2Fa%3Fb" and e["subject"] == "zalo:42"
    assert "Bếp" not in json.dumps({k: v for k, v in e.items() if k != "data"})


def test_given_an_own_message_then_it_has_no_subject():
    """Risk: the owner's account becomes the customer of an order typed for someone else (preorder 5.1)."""
    assert "subject" not in message_event(msg(is_self=True, sender_id=""), new_traceparent())


def test_given_a_key_without_a_conversation_then_it_is_refused():
    with pytest.raises(ValueError):
        conversation_key("1765593000000_42")
