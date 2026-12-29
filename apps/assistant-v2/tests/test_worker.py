"""What the loop does for each status of what it depends on: the queue, the model, the order book, the handlers and the
stop. Each is a fake behind its port, except in one test, which drops connections on a real socket. No test waits: the
stop keeps how long it was asked to. What a decision, a
handler or the HTTP client does has its own tests."""

import datetime as dt
import json
import random
import socket
import struct
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest
from opentelemetry import trace
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant import worker
from assistant.adapters.event_queue import EventQueueClient, QueueError
from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.event_queue import Delivery, EventQueue
from assistant.failures import Failure, InvalidEvent, Unavailable
from assistant.handled import Handled, Outcome
from assistant.order_book import OpenOrder
from assistant.preorder import ZALO_MESSAGE_V1
from assistant.question import MakeQuestion
from assistant.telemetry.log import start_log
from assistant.voice import COMMAND_V1
from assistant.voice.question import question as voice_question
from tests.fake_event_queue import sample_events
from tests.fake_order_book import FakeOrderBook
from tests.preorder_answer import preorder_answer
from tests.questions import question

EVENTS = [CloudEvent.model_validate(e) for e in sample_events()]
SPOKEN = next(e for e in EVENTS if e.type == COMMAND_V1)
ZALO = next(e for e in EVENTS if e.type == ZALO_MESSAGE_V1)
UNKNOWN = SPOKEN.model_copy(update={"id": "unknown", "type": "intake.fax.page.v1"})

COMMAND = TextPart('{"tool": "kitchen_command", "customer": "Mai", "op": "total", "qty": 4}')
ORDER = preorder_answer("record_order", op="add", qty=2, date=None)
DONE = Handled("done")


class FakeQueue:
    """The event queue, in memory. A released event is ready again, in its place. An event that is taken and neither
    acked nor released stays in `left`, but is not given again."""

    def __init__(self, *events: CloudEvent, **errors: list[Exception]) -> None:
        self.left = list(events)
        self.asked: list[Sequence[str]] = []
        self.calls: list[str] = []  # each call that worked or failed, but not an empty consume
        self._ready = list(events)
        self._errors = errors  # what `consume`, `ack` and `release` raise first, one error for each call

    def _call(self, name: str) -> None:
        self.calls.append(name)
        if errors := self._errors.get(name):
            raise errors.pop(0)

    def consume(self, queues: Sequence[str]) -> Delivery | None:
        self.asked.append(queues)
        if not self._ready and not self._errors.get("consume"):
            return None
        self._call("consume")
        return Delivery(self._ready.pop(0), seq=1, lease="lease")

    def ack(self, delivery: Delivery) -> None:
        self._call("ack")
        self.left.remove(delivery.event)

    def release(self, delivery: Delivery) -> None:
        self._call("release")
        self._ready.insert(0, delivery.event)

    def publish(self, queue: str, event: CloudEvent) -> None:
        raise AssertionError("the worker itself publishes nothing")


@dataclass
class FakeHandler:
    """Says it did `done`, or first raises each of `errors`. It keeps what it was given."""

    done: Handled = DONE
    late: Handled | None = None  # what it says of every event before the model is asked
    intent: str = "fake"
    version: int = 7
    channel: str = "fake"
    question: MakeQuestion = question  # the real one of the event's kind
    outcomes: tuple[Outcome, ...] = ()
    errors: list[Exception] = field(default_factory=list)
    during: Callable[[], None] = lambda: None  # what happens while it handles a decision
    handled: list[str] = field(default_factory=list)  # event ids
    unanswered: list[str] = field(default_factory=list)  # event ids
    traces: list[int] = field(default_factory=list)  # the trace that was current for each decision

    def too_late(self, event: CloudEvent) -> Handled | None:
        return self.late

    def handle(self, event: CloudEvent, decision: Decision) -> Handled:
        self.during()
        if self.errors:
            raise self.errors.pop(0)
        self.handled.append(event.id)
        self.traces.append(trace.get_current_span().get_span_context().trace_id)
        return self.done

    def no_answer(self, event: CloudEvent) -> Handled:
        self.unanswered.append(event.id)
        return self.done


class StopWhenIdle(threading.Event):
    """A stop that comes during the first wait of an idle worker, or during wait number `at`, as Ctrl+C would. It keeps
    how long the worker asked to wait, and does not wait."""

    def __init__(self, at: int | None = None) -> None:
        super().__init__()
        self.waits: list[float | None] = []
        self._at = at

    def wait(self, timeout: float | None = None) -> bool:
        self.waits.append(timeout)
        if timeout == worker.IDLE_SECONDS or len(self.waits) == self._at:
            self.set()
        return self.is_set()


@pytest.fixture(autouse=True)
def longest_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each wait after a failure is the whole step, not a random part of it, so a test can tell them apart."""
    monkeypatch.setattr(random, "uniform", lambda low, high: high)


def model_says(part: TextPart) -> FunctionModel:
    return FunctionModel(lambda messages, info: ModelResponse(parts=[part]))


def model_down(error: Exception, times: int) -> FunctionModel:
    """A model that fails this many times, then answers with the command."""
    left = [error] * times

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if left:
            raise left.pop()
        return ModelResponse(parts=[COMMAND])

    return FunctionModel(answer)


@dataclass
class OrderBookDownOnce(FakeOrderBook):
    down: bool = True

    def open_orders(self, customer_id: str, from_day: dt.date, as_of: dt.datetime) -> list[OpenOrder]:
        if self.down:
            self.down = False
            raise Unavailable("order book: HTTP 503")
        return super().open_orders(customer_id, from_day, as_of)


def run(
    queue: EventQueue,
    *,
    model: FunctionModel | None = None,
    order_book: FakeOrderBook | None = None,
    voice: FakeHandler | None = None,
    preorder: FakeHandler | None = None,
    stop: threading.Event | None = None,
) -> None:
    """Run the worker on this queue. Everything not given works, and the run ends once the queue is empty."""
    start_log()  # to the stdout of this test
    handlers = {
        COMMAND_V1: voice or FakeHandler(channel="voice"),
        ZALO_MESSAGE_V1: preorder or FakeHandler(channel="zalo"),
    }
    worker.run(queue, model or model_says(COMMAND), order_book or FakeOrderBook(), handlers, stop or StopWhenIdle())


def logged(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    """The log lines written since the last call, without those of tests/test_pipeline.py. The command's words and name
    are in none of them (Q-SEC-4)."""
    out = capsys.readouterr().out
    assert "Mai" not in out and SPOKEN.data["transcript"] not in out
    return [line for line in map(json.loads, out.splitlines()) if line["event"] != "pipeline_state"]


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_a_waiting_event_is_handled_logged_and_removed(capsys: pytest.CaptureFixture[str]) -> None:
    """Given an event waiting and everything working, when the worker runs, then it asks for spoken commands first,
    logs the event's key, what was decided and what was done in the event's trace, and removes the event: protects
    against an event that is handed out again or cannot be found, and against a chef who waits behind messages."""
    queue, voice = FakeQueue(SPOKEN), FakeHandler(channel="voice")

    run(queue, voice=voice)

    handled, idle = logged(capsys)
    assert (handled["event"], handled["key"], handled["type"]) == ("event_handled", SPOKEN.id, COMMAND_V1)
    assert (handled["intent"], handled["intent_version"], handled["status"]) == ("fake", 7, "done")
    assert handled["decision"] == {"kind": "kitchen_command", "op": "total", "qty": 4}
    assert SPOKEN.traceparent is not None and handled["trace_id"] == SPOKEN.traceparent.split("-")[1]
    assert idle["event"] == "no_event"
    assert voice.handled == [SPOKEN.id]
    assert queue.left == []
    assert queue.asked[0] == ("inbox.voice", "inbox.zalo")


def test_the_order_of_the_handlers_is_the_priority_of_their_inboxes() -> None:
    """Given handlers in an order, two of them for one channel, when the worker runs, then it asks for each channel's
    inbox once, in that order (order-intake 3.3): protects against a chef who waits behind messages, and an inbox that
    nobody reads because it was not added to a list somewhere else."""
    queue = FakeQueue()
    handlers = {
        "a.v1": FakeHandler(channel="urgent"),
        "b.v1": FakeHandler(channel="slow"),
        "b.v2": FakeHandler(channel="slow"),
    }

    worker.run(queue, model_says(COMMAND), FakeOrderBook(), handlers, StopWhenIdle())

    assert queue.asked == [("inbox.urgent", "inbox.slow")]


def test_a_new_kind_of_event_needs_only_its_handler(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a handler for a type that no other code knows, when such an event waits, then its own question is asked and
    its handler carries out the decision: protects against a kind that has a handler and no question, whose events
    would be logged as unanswered and removed."""
    start_log()
    queue = FakeQueue(UNKNOWN)
    fax = FakeHandler(channel="fax", question=lambda event: voice_question(SPOKEN))

    worker.run(queue, model_says(COMMAND), FakeOrderBook(), {UNKNOWN.type: fax}, StopWhenIdle())

    assert logged(capsys)[0]["decision"] == {"kind": "kitchen_command", "op": "total", "qty": 4}
    assert (fax.handled, fax.unanswered, queue.left) == ([UNKNOWN.id], [], [])


def test_an_empty_queue_makes_the_worker_wait(capsys: pytest.CaptureFixture[str]) -> None:
    """Given an empty queue, when the worker runs, then it logs `no_event` and waits a second: protects against a
    worker that asks the queue again with no pause."""
    stop = StopWhenIdle()

    run(FakeQueue(), stop=stop)

    assert [line["event"] for line in logged(capsys)] == ["no_event"]
    assert stop.waits == [1.0]


def test_each_kind_of_event_goes_to_its_own_handler() -> None:
    """Given a Zalo message, when it is handled, then only the pre-order handler gets its decision: protects against a
    decision carried out by the wrong kind's rules."""
    preorder, voice = FakeHandler(), FakeHandler()

    run(FakeQueue(ZALO), model=model_says(ORDER), preorder=preorder, voice=voice)

    assert (preorder.handled, voice.handled) == ([ZALO.id], [])


def test_the_handler_runs_in_the_events_trace() -> None:
    """Given an event with a trace, when its decision is carried out, then that trace is current: protects against a
    call to the order book that cannot be found from the event."""
    voice = FakeHandler()

    run(FakeQueue(SPOKEN), voice=voice)

    assert SPOKEN.traceparent is not None
    assert [f"{t:032x}" for t in voice.traces] == [SPOKEN.traceparent.split("-")[1]]


# --- stop -------------------------------------------------------------------------------------------------------------


def test_a_stop_before_the_run_takes_no_event() -> None:
    """Given a stop that came during setup, when the worker runs, then it does not ask the queue: protects against
    handling an event after the user asked to stop."""
    queue, stop = FakeQueue(SPOKEN), threading.Event()
    stop.set()

    run(queue, stop=stop)

    assert queue.asked == []


def test_a_stop_during_an_event_ends_the_run_after_that_event() -> None:
    """Given two events waiting, when the stop comes while the first is handled, then the first is removed and the
    second is left: protects against a stop that drops the event in hand, or that works through the whole queue."""
    second = SPOKEN.model_copy(update={"id": "second"})
    queue, stop = FakeQueue(SPOKEN, second), threading.Event()

    run(queue, voice=FakeHandler(during=stop.set), stop=stop)

    assert queue.left == [second]


# --- error conditions -------------------------------------------------------------------------------------------------


def test_a_dropped_queue_connection_does_not_stop_the_worker(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a queue that drops the connection on one consume, when the worker runs, then it logs the failure, asks
    again and handles the event: protects against a worker that one dropped connection stops."""
    queue = FakeQueue(SPOKEN, consume=[Unavailable("event queue consume: ReadError")])

    run(queue)

    lines = logged(capsys)
    assert [line["event"] for line in lines] == ["take_failed", "event_handled", "no_event"]
    assert (lines[0]["error"], lines[0]["reason"]) == ("Unavailable", "event queue consume: ReadError")
    assert queue.left == []


@pytest.mark.parametrize(
    ("reset", "error"), [(True, "ReadError"), (False, "RemoteProtocolError")], ids=["reset", "closed"]
)
def test_a_connection_dropped_on_the_wire_does_not_stop_the_worker(
    capsys: pytest.CaptureFixture[str], reset: bool, error: str
) -> None:
    """Given the real client and a server that resets or closes the first connection without an answer, when the worker
    runs, then it logs the failure and asks again: protects against a worker that expects another error than the one
    the HTTP client raises for a drop."""

    def serve(server: socket.socket) -> None:
        for first in (True, False):
            connection, _ = server.accept()
            with connection, connection.makefile("rb") as request:
                length = 0
                while (header := request.readline().strip().lower()) != b"":
                    if header.startswith(b"content-length:"):
                        length = int(header.split(b":")[1])
                request.read(length)  # bytes left unread would turn a close into a reset
                if not first:
                    connection.sendall(b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n")
                elif reset:  # closing with no time to linger sends a reset
                    connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

    with socket.create_server(("127.0.0.1", 0)) as server:
        threading.Thread(target=serve, args=(server,), daemon=True).start()
        with EventQueueClient(f"http://127.0.0.1:{server.getsockname()[1]}", "test-key") as queue:
            run(queue)

    failed, idle = logged(capsys)
    assert (failed["event"], failed["reason"]) == ("take_failed", f"event queue consume: {error}")
    assert idle["event"] == "no_event"


def test_an_event_the_model_gives_no_usable_answer_to_is_removed(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a model that answers in plain text, when the worker runs, then the handler is told there is no answer, only
    the kind of error is logged, and the event is removed: protects the queue from an event that would stop every
    later run, the chef from waiting for an answer, and the customer's words from the output (Q-SEC-4)."""
    queue, voice = FakeQueue(SPOKEN), FakeHandler(Handled("failed", "not_understood", answered=True))

    run(queue, model=model_says(TextPart("Dạ em ghi rồi ạ")), voice=voice)

    line = logged(capsys)[0]
    assert line["decision"] == {"kind": "no_usable_answer", "error": "UnexpectedModelBehavior"}
    assert (line["status"], line["reason"], line["answered"]) == ("failed", "not_understood", True)
    assert (voice.handled, voice.unanswered) == ([], [SPOKEN.id])
    assert queue.left == []


def test_an_event_of_an_unknown_type_is_removed(capsys: pytest.CaptureFixture[str]) -> None:
    """Given an event of a type with no handler, when the worker runs, then it is logged and removed: protects the
    queue from an event that would stop every later run."""
    queue = FakeQueue(UNKNOWN)

    run(queue)

    line = logged(capsys)[0]
    assert (line["key"], line["type"]) == ("unknown", "intake.fax.page.v1")
    assert (line["status"], line["reason"]) == ("failed", "unknown type")
    assert line["decision"] == {"kind": "no_usable_answer", "error": "ValueError"}
    assert queue.left == []


@pytest.mark.parametrize(
    "error",
    [Unavailable("model: no connection"), InvalidEvent("order book: HTTP 422"), KeyError("Mai")],
    ids=["unavailable", "invalid", "unknown"],
)
def test_an_event_that_fails_is_given_back_and_tried_again(
    capsys: pytest.CaptureFixture[str], error: Exception
) -> None:
    """Given a handler that fails once, with a failure the worker knows or with one it does not, when the worker runs,
    then the failure is logged with the event's key, the event is given back before the wait, and the next try handles
    and removes it: protects against a run that one failure stops, a new component that needs a change here, an event
    held during the wait, and a customer's words in the log (Q-SEC-4)."""
    queue, voice, stop = FakeQueue(SPOKEN), FakeHandler(errors=[error]), StopWhenIdle()

    run(queue, voice=voice, stop=stop)

    failed, handled, _ = logged(capsys)
    assert (failed["event"], failed["key"], failed["error"]) == ("event_not_handled", SPOKEN.id, type(error).__name__)
    assert failed.get("reason") == (error.reason if isinstance(error, Failure) else None)
    assert failed["level"] == ("WARNING" if isinstance(error, Unavailable) else "ERROR")
    assert (handled["event"], handled["status"]) == ("event_handled", "done")
    assert queue.calls == ["consume", "release", "consume", "ack"]
    assert stop.waits == [2.0, worker.IDLE_SECONDS]
    assert queue.left == []


def test_a_long_outage_loses_no_event_and_the_waits_grow() -> None:
    """Given a model that is down for 100 tries, when the worker runs, then it keeps trying, waits longer each time up
    to a minute, and handles the event once the model is back (preorder 6.3): protects an order from being given up in
    an outage, and a service that is coming back from a flood of tries."""
    queue, voice, stop = FakeQueue(SPOKEN), FakeHandler(), StopWhenIdle()

    run(queue, model=model_down(Unavailable("model: no connection"), times=100), voice=voice, stop=stop)

    assert stop.waits == [2.0, 4.0, 8.0, 16.0, 32.0] + [60.0] * 95 + [worker.IDLE_SECONDS]
    assert (voice.handled, queue.left) == ([SPOKEN.id], [])


def test_a_handled_event_makes_the_next_failure_a_first_one() -> None:
    """Given two events that each fail twice, when the worker runs, then the waits start again from the first step after
    the first event is handled: protects the next order from the long wait of an outage that is over."""
    down, second = Unavailable("order book: HTTP 503"), SPOKEN.model_copy(update={"id": "second"})
    voice, stop = FakeHandler(errors=[down, down]), StopWhenIdle()
    again: list[bool] = []

    def fail_twice_more() -> None:
        if voice.handled and not again:
            again.append(True)
            voice.errors.extend([down, down])

    voice.during = fail_twice_more

    run(FakeQueue(SPOKEN, second), voice=voice, stop=stop)

    assert voice.handled == [SPOKEN.id, "second"]
    assert stop.waits == [2.0, 4.0, 2.0, 4.0, worker.IDLE_SECONDS]


def test_an_order_book_that_cannot_be_read_does_not_lose_the_message() -> None:
    """Given an order book that is down when the turn reads the open orders, when the worker runs on a Zalo message,
    then the message is tried again and handled: protects an order from being removed as "no usable answer"."""
    queue, preorder = FakeQueue(ZALO), FakeHandler()

    run(queue, model=model_says(ORDER), order_book=OrderBookDownOnce(), preorder=preorder)

    assert (preorder.handled, preorder.unanswered, queue.left) == ([ZALO.id], [], [])


def test_an_event_that_is_too_late_is_settled_without_the_model(capsys: pytest.CaptureFixture[str]) -> None:
    """Given an event whose handler says its time has passed, and a model that is down, when the worker runs, then what
    the handler did is logged and the event is removed: protects the chef from waiting for an outage to end, and the
    commands behind from one that can no longer be carried out."""
    queue = FakeQueue(SPOKEN)
    voice = FakeHandler(late=Handled("failed", "result_unknown", answered=True))

    run(queue, model=model_down(Unavailable("model: no connection"), times=1), voice=voice)

    line = logged(capsys)[0]
    assert (line["event"], line["status"], line["reason"]) == ("event_handled", "failed", "result_unknown")
    assert "decision" not in line
    assert (voice.handled, queue.left) == ([], [])


@pytest.mark.parametrize("call", ["ack", "release"])
def test_a_queue_that_is_down_is_asked_to_settle_until_it_answers(
    capsys: pytest.CaptureFixture[str], call: str
) -> None:
    """Given a queue that goes down twice when an event is acked or given back, when the worker runs, then the same call
    is made until it works, and the event is handled once: protects against an event that waits out its lease, and
    against asking the model again for an event that was handled."""
    errors = {call: [Unavailable(f"event queue {call}: HTTP 503")] * 2}
    queue = FakeQueue(SPOKEN, **errors)
    voice = FakeHandler(errors=[RuntimeError("once")] if call == "release" else [])

    run(queue, voice=voice)

    assert [c for c in queue.calls if c == call] == [call] * 3
    assert [line["key"] for line in logged(capsys) if line["event"] == "settle_failed"] == [SPOKEN.id] * 2
    assert (voice.handled, queue.left) == ([SPOKEN.id], [])


def test_a_lost_lease_is_logged_and_the_run_goes_on(capsys: pytest.CaptureFixture[str]) -> None:
    """Given an ack the queue refuses because the lease was lost, when the worker runs, then it logs that, does not ack
    again, and handles the next event (voice-commands 7.6): protects against a run that one late ack stops or holds."""
    second = SPOKEN.model_copy(update={"id": "second"})
    queue, voice = FakeQueue(SPOKEN, second, ack=[QueueError("event queue ack: HTTP 409")]), FakeHandler()

    run(queue, voice=voice)

    [refused] = [line for line in logged(capsys) if line["event"] == "settle_failed"]
    assert (refused["key"], refused["reason"]) == (SPOKEN.id, "event queue ack: HTTP 409")
    assert queue.calls == ["consume", "ack", "consume", "ack"]
    assert voice.handled == [SPOKEN.id, "second"]


@pytest.mark.parametrize("call", ["consume", "ack", "release"])
def test_a_stop_ends_the_wait_after_a_failure(call: str) -> None:
    """Given a queue that is down, when the stop comes during the wait, then the run ends without another try: protects
    against a Ctrl+C that does nothing until the queue is back."""
    queue = FakeQueue(SPOKEN, **{call: [Unavailable(f"event queue {call}: HTTP 503")] * 9})
    voice = FakeHandler(errors=[RuntimeError("once")] if call == "release" else [])

    run(queue, voice=voice, stop=StopWhenIdle(at=1))

    assert queue.calls[-1] == call and queue.calls.count(call) == 1
    assert queue.left == [SPOKEN]
