"""Every event the reader publishes against the published JSON Schema, and every example against it (ADR-0027,
order-intake 2.design.md "Envelope")."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from zalo_reader.events import VN_TZ, Message
from zalo_reader.trace_context import new_traceparent
from zalo_reader.wire import conversation_key, message_event

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts"


def validator(name: str) -> Draft202012Validator:
    schema = json.loads((CONTRACTS / f"{name}.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


MESSAGE = validator("intake.zalo.message.v1")


def msg(**kw) -> Message:
    base = {
        "key": "g8209/1765593000000_42",
        "chat": "Bếp",
        "sender": "Mai",
        "is_self": False,
        "text": "mai 2 phần",
        "sent_at": datetime(2026, 12, 13, 9, 30, tzinfo=VN_TZ),
        "sender_id": "42",
        "is_group": True,
    }
    return Message(**(base | kw))


@pytest.mark.parametrize(
    "m",
    [
        msg(),
        msg(sender_id="", is_self=True),
        msg(key="a%2Fb/1_2", text="ít cơm"),
        msg(key="u42/1_2", chat="Mai", is_group=False),
        msg(chat=""),
    ],
)
def test_given_a_message_then_its_event_is_valid_by_the_schema(m):
    """Risk: the reader publishes an event that breaks the published schema."""
    MESSAGE.validate(message_event(m, new_traceparent()))


@pytest.mark.parametrize("name", ["message", "message-own"])
def test_given_an_example_then_it_is_valid_by_the_schema(name):
    MESSAGE.validate(json.loads((CONTRACTS / "examples" / f"{name}.json").read_text()))


def test_given_a_message_then_the_event_carries_the_zalo_attributes_and_never_the_title_in_them():
    """Risk: a renamed group changes the source, or its title (with names in it) reaches an attribute the queue
    reads."""
    e = message_event(msg(key="g 1/a?b/1765593000000_42"), "00-" + "1" * 32 + "-" + "2" * 16 + "-01")
    assert e["source"] == "/channels/zalo/g%201%2Fa%3Fb" and e["subject"] == "zalo:42"
    assert "Bếp" not in json.dumps({k: v for k, v in e.items() if k != "data"})


@pytest.mark.parametrize(
    ("is_group", "chat", "expected"),
    [
        (True, "Bếp", {"kind": "group", "name": "Bếp"}),
        (False, "Mai", {"kind": "private", "name": "Mai"}),
        (True, "", {"kind": "group"}),
    ],
)
def test_given_a_group_or_private_chat_then_the_event_says_which_with_the_chat_name(is_group, chat, expected):
    """Risk: the Assistant cannot tell a group's message from a private one, or which group it came from."""
    assert message_event(msg(is_group=is_group, chat=chat), new_traceparent())["data"]["chat"] == expected


def test_given_an_event_from_before_data_chat_then_it_is_still_valid():
    """Risk: adding data.chat breaks the events already in the queue, or a consumer's own v1 events."""
    old = json.loads((CONTRACTS / "examples" / "message.json").read_text())
    del old["data"]["chat"]
    MESSAGE.validate(old)


def test_given_a_chat_that_is_neither_group_nor_private_then_the_schema_rejects_it():
    """Risk: a schema that accepts any kind lets a typo through to the Assistant."""
    bad = json.loads((CONTRACTS / "examples" / "message.json").read_text())
    bad["data"]["chat"] = {"kind": "channel", "name": "Bếp"}
    assert not MESSAGE.is_valid(bad)


def test_given_an_own_message_then_it_has_no_subject():
    """Risk: the owner's account becomes the customer of an order typed for someone else (preorder 5.1)."""
    assert "subject" not in message_event(msg(is_self=True, sender_id=""), new_traceparent())


@pytest.mark.parametrize("key", ["1765593000000_42", "/g8209/1765593000000_42", "g8209/"])
def test_given_a_key_without_a_conversation_then_it_is_refused(key):
    """Risk: an event whose id or source breaks the schema reaches the queue."""
    with pytest.raises(ValueError):
        conversation_key(key)


def test_given_a_message_whose_time_has_no_offset_then_no_event_is_built():
    """Risk: an event whose time breaks the schema reaches the queue."""
    with pytest.raises(ValueError):
        message_event(msg(sent_at=datetime(2026, 12, 13, 9, 30)), new_traceparent())
