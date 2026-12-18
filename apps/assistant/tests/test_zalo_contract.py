"""The Zalo reader's events against their published JSON Schemas (ADR-0027, order-intake 2.design.md "Envelope").

The schemas and examples are owned by the producer, `apps/zalo-reader/contracts/`. Neither app imports the other:
the Assistant's side of the contract is that every event it builds is valid and every example it reads is understood."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from assistant.contracts import reader_state, zalo_message
from assistant.events import VN_TZ, Message, ReaderState, ReaderStatus
from assistant.intake_queue import CloudEvent
from tests.zalo_side import message_event, state_event

CONTRACTS = Path(__file__).resolve().parents[2] / "zalo-reader" / "contracts"
NOW = datetime(2026, 12, 13, 9, 30, tzinfo=VN_TZ)
TP = "00-" + "1" * 32 + "-" + "2" * 16 + "-01"


def validator(name: str) -> Draft202012Validator:
    schema = json.loads((CONTRACTS / f"{name}.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def example(name: str) -> dict:
    return json.loads((CONTRACTS / "examples" / f"{name}.json").read_text())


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


@pytest.mark.parametrize("m", [msg(), msg(sender_id="", is_self=True), msg(key="a%2Fb/1_2", text="Ghi chú: ít cơm")])
def test_given_a_message_then_the_event_it_builds_is_valid_by_the_schema(m):
    """Risk: the Assistant's reading of the event drifts from the file the reader's author publishes."""
    MESSAGE.validate(message_event(m, TP).to_dict())


@pytest.mark.parametrize("name", ["message", "message-own"])
def test_given_a_message_example_then_it_is_valid_and_the_assistant_reads_it(name):
    """Risk: an example drifts from its schema, or the Assistant cannot read what the reader's author shows."""
    raw = example(name)
    MESSAGE.validate(raw)
    m = zalo_message.to_message(CloudEvent.from_dict(raw))
    assert (m.key, m.text, m.is_self) == (raw["id"], raw["data"]["text"], raw["data"]["is_self"])
    assert m.sender_id == raw.get("subject", "zalo:")[len("zalo:") :]


@pytest.mark.parametrize("status", [s for s in ReaderStatus if s is not ReaderStatus.NOT_RUNNING])
def test_given_any_reader_state_then_the_event_it_builds_is_valid_by_the_schema(status):
    """Risk: a state the reader can be in is missing from the schema's list."""
    STATE.validate(state_event(ReaderState(status, fatal=False), TP).to_dict())


@pytest.mark.parametrize(
    "name, state, fatal",
    [
        ("reader-state-ready", ReaderStatus.READY, False),
        ("reader-state-browser-failed", ReaderStatus.BROWSER_FAILED, True),
    ],
)
def test_given_a_state_example_then_it_is_valid_and_the_assistant_reads_it(name, state, fatal):
    raw = example(name)
    STATE.validate(raw)
    assert reader_state.to_state(CloudEvent.from_dict(raw)) == ReaderState(state, fatal=fatal)


def test_given_an_event_that_breaks_the_contract_then_the_schema_rejects_it():
    """Risk: a schema that accepts everything protects nothing."""
    bad = example("message") | {"type": "intake.zalo.message.v2"}
    assert not MESSAGE.is_valid(bad)
    assert not MESSAGE.is_valid({k: v for k, v in example("message").items() if k != "time"})
    assert not STATE.is_valid(example("reader-state-ready") | {"data": {"state": "SLEEPING", "fatal": False}})


def test_given_an_event_when_unwrapped_then_the_same_message_comes_back_without_the_title():
    m = zalo_message.to_message(message_event(msg(), TP))
    assert (m.key, m.sender, m.is_self, m.text, m.sender_id, m.chat) == (
        "g8209/1765593000000_42",
        "Mai",
        False,
        "mai 2 phần",
        "42",
        "",
    )


@pytest.mark.parametrize(
    "event",
    [
        CloudEvent(id="g1/1", source="/channels/zalo/g1", type="intake.voice.command.v1", time=NOW, data={"text": "x"}),
        CloudEvent(id="g1/1", source="/channels/zalo/g1", type=zalo_message.MESSAGE_V1, data={"text": "x"}),
        CloudEvent(id="g1/1", source="/channels/zalo/g1", type=zalo_message.MESSAGE_V1, time=NOW, data={"a": "x"}),
    ],
)
def test_given_an_event_that_is_not_a_zalo_message_then_unwrapping_refuses_it(event):
    with pytest.raises(ValueError):
        zalo_message.to_message(event)


@pytest.mark.parametrize(
    "data",
    [None, {"state": "NOPE", "fatal": False}, {"state": "READY"}, {"state": "NOT_RUNNING", "fatal": False}],
)
def test_given_an_event_that_is_not_a_reader_state_then_unwrapping_refuses_it(data):
    """Risk: NOT_RUNNING is the Assistant's own word; a reader that published it would hide a real state."""
    e = CloudEvent(id="1", source="/s", type=reader_state.READER_STATE_V1, time=NOW, data=data)
    with pytest.raises(ValueError):
        reader_state.to_state(e)
