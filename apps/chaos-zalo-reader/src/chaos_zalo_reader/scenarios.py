"""What is sent to break the pipeline. Data only: nothing here sends anything.

No message may become an order or a note, because the queue can be the real one. So each is from a chat the kitchen
takes no orders in, or cannot be read as an order at all; `cannot_order` checks it before each send. Every id starts
with `chaos-`, so the messages can be found and removed. Use invented words only.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

INBOX = "inbox.zalo"
MESSAGE_V1 = "intake.zalo.message.v1"
VOICE_V1 = "intake.voice.command.v1"
UNKNOWN = "chaos.unknown.v1"
MARK = "chaos-"
# Not the kitchen's group, so the Assistant skips the message before it asks the model (preorder 5.3).
OTHER_CHAT = {"kind": "group", "name": "Chaos: không phải nhóm đặt cơm"}

# The body of a publish: a dict, or bytes when Python would not write it.
Body = dict[str, Any] | bytes


def event(**changes: Any) -> dict[str, Any]:
    """A valid message from a chat that takes no orders, with `changes`."""
    chat = uuid.uuid4().hex
    return {
        "specversion": "1.0",
        "id": f"{MARK}{chat}/1_1",
        "source": f"/channels/zalo/{MARK}{chat}",
        "type": MESSAGE_V1,
        "datacontenttype": "application/json",
        "time": datetime.now(UTC).isoformat(),
        "traceparent": f"00-{uuid.uuid4().hex}-{uuid.uuid4().hex[:16]}-01",
        "subject": f"zalo:{MARK}{chat}",
        "data": _data(),
    } | changes


def _data(**changes: Any) -> dict[str, Any]:
    return {"text": "thử", "sender": "Chaos", "is_self": False, "chat": OTHER_CHAT} | changes


def put(e: Any) -> dict[str, Any]:
    return {"queue": INBOX, "event": e}


def cannot_order(body: Body) -> bool:
    """Whether the Assistant can make no order and no note from it, whatever its model answers."""
    if isinstance(body, bytes):
        return MESSAGE_V1.encode() not in body and VOICE_V1.encode() not in body
    e = body["event"]
    if not isinstance(e, dict):
        return True
    data = e.get("data")
    match e.get("type"):
        case "intake.zalo.message.v1":
            if not isinstance(data, dict) or not isinstance(data.get("text"), str):
                return True  # nothing to read
            return data.get("chat") == OTHER_CHAT
        case "intake.voice.command.v1":
            return not (isinstance(data, dict) and "transcript" in data)
        case _:
            return True


def _one(**changes: Any) -> Callable[[], Iterator[Body]]:
    return lambda: iter([put(event(**changes))])


def _each(field: str, *values: Any) -> Callable[[], Iterator[Body]]:
    return lambda: (put(event(**{field: value})) for value in values)


def _malformed() -> Iterator[Body]:
    yield b""
    yield b'{"queue": "inbox.zalo", "event": {'
    yield b"\xff\xfe\x00"
    yield b"[]"
    yield json.dumps({"queue": "", "event": event(type=UNKNOWN)}).encode()
    yield json.dumps({"queue": "q" * 101, "event": event(type=UNKNOWN)}).encode()
    yield put("text")
    yield put(None)


def _missing_parts() -> Iterator[Body]:
    for part in ("id", "source", "type", "specversion", "time", "subject", "traceparent", "data"):
        e = event()
        del e[part]
        yield put(e)


def _wrong_types() -> Iterator[Body]:
    values: tuple[Any, ...] = (7, True, {"a": 1}, [])
    for part in ("id", "source", "type", "specversion", "time", "subject", "traceparent", "datacontenttype"):
        for value in values:
            yield put(event(**{part: value}))


def _wrong_data() -> Iterator[Body]:
    shapes: tuple[Any, ...] = (None, "text", 7, [], {}, {"text": None}, {"text": 7}, {"text": {"text": "thử"}})
    for data in shapes:
        yield put(event(data=data))
    for field, value in (("sender", None), ("sender", ["An"]), ("sender", " "), ("is_self", "yes"), ("text", "")):
        yield put(event(data=_data(**{field: value})))


def _nul() -> Iterator[Body]:
    yield put(event(data=_data(text="thử\x00")))
    yield put(event(subject="zalo:\x00"))


def _nested(depth: int) -> Callable[[], Iterator[Body]]:
    def bodies() -> Iterator[Body]:
        e = json.dumps(event(type=UNKNOWN, data="HERE")).replace('"HERE"', "[" * depth + "]" * depth)
        yield f'{{"queue": "{INBOX}", "event": {e}}}'.encode()

    return bodies


def _odd_id() -> Iterator[Body]:
    odd = "ầ" + "\u0301" * 200 + "\u202e\u200b👩\u200d👩\u200d👧\n{}\"'"
    yield put(event(id=f"{MARK}{uuid.uuid4().hex}/{odd}"))


def _broken_voice() -> Iterator[Body]:
    commands: tuple[Any, ...] = (None, [], {}, {"deadline": 0})
    for data in commands:
        yield put(event(type=VOICE_V1, data=data))


def _duplicates() -> Iterator[Body]:
    e = event()
    for _ in range(10):
        yield put(e)
    yield put(e | {"data": _data(text="khác")})


def _flood() -> Iterator[Body]:
    for n in range(200):
        yield put(event(data=_data(text=f"tin {n}")))


@dataclass(frozen=True)
class Scenario:
    name: str
    tries: str  # what it tries to break
    bodies: Callable[[], Iterator[Body]]


SCENARIOS = (
    # What the queue should refuse
    Scenario("malformed", "the queue's API: bodies that are not JSON, no event, a bad queue name", _malformed),
    Scenario("missing-parts", "the envelope: each event lacks one attribute", _missing_parts),
    Scenario("wrong-types", "the envelope: a number, a list or an object where a text belongs", _wrong_types),
    Scenario("too-large", "the size limit of a body", lambda: iter([put(event(data=_data(text="thử " * 30_000)))])),
    Scenario("nul-character", "the database: it cannot store U+0000", _nul),
    Scenario("half-emoji", "the database: half of an emoji is no character", _one(data=_data(text="\ud83d"))),
    Scenario("bad-dates", "the database: 30 February, hour 25, offset +99:99",
             _each("time", "2026-02-30T09:00:00+07:00", "2026-01-01T25:00:00Z", "2026-01-01T09:00:00+99:99")),
    Scenario("long-id", "the database's index: an id of 30,000 characters",
             lambda: iter([put(event(id=MARK + "".join(uuid.uuid4().hex for _ in range(940))))])),
    Scenario("nested-40000", "the database: 40,000 lists inside each other", _nested(40_000)),
    # What the queue takes, and the Assistant must survive
    Scenario("nested-2500", "the Assistant's JSON reader: 2,500 lists inside each other", _nested(2_500)),
    Scenario("year-1", "the Assistant: a date before year 1, once in UTC", _one(time="0001-01-01T00:00:00+07:00")),
    Scenario("year-9999", "the Assistant: a date after year 9999, once in Vietnam", _one(time="9999-12-31T23:59:59Z")),
    Scenario("year-10000", "the Assistant: a year of five digits", _one(time="10000-01-01T00:00:00Z")),
    Scenario("wrong-data", "code that trusts the shape of `data`", _wrong_data),
    Scenario("unknown-type", "the choice of a handler", _each("type", UNKNOWN, "intake.zalo.message.v99", " ")),
    Scenario("odd-attributes", "the envelope: 500 more attributes, some with Python's own names",
             lambda: iter([put(event(**{f"x{n}": n for n in range(500)}, model_config=1, __class__="x", lease="x"))])),
    Scenario("bad-trace", "telemetry: trace headers that are none",
             _each("traceparent", "", "00-zz-\n-01", "0" * 5_000, "ff-" + "0" * 32 + "-" + "0" * 16 + "-00")),
    Scenario("odd-unicode", "logs and telemetry: stacked accents, direction marks, joined emoji in the id", _odd_id),
    Scenario("broken-voice", "the voice handler: commands with nothing in them", _broken_voice),
    Scenario("bad-reply-queue", "the answer to a broken command: a queue name that is too long",
             _one(type=VOICE_V1, data={}, replyto="r" * 101)),
    Scenario("reply-to-inbox", "a loop: the answer to a broken command goes back to the inbox",
             _one(type=VOICE_V1, data={}, replyto=INBOX)),
    Scenario("duplicates", "one message 10 times, then with other words", _duplicates),
    Scenario("flood", "speed: 200 messages at once", _flood),
)  # fmt: skip
