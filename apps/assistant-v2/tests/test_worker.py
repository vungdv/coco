"""What the loop does for each status of what it depends on: the queue, the model, the order book, the handlers and the
stop. Each is a fake behind its port, except in one test, which drops connections on a real socket. What a decision, a
handler or the HTTP client does has its own tests."""

import datetime as dt
import json
import socket
import struct
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx2
import pytest
from opentelemetry import trace
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant import worker
from assistant.adapters.event_queue import EventQueueClient
from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.event_queue import Delivery, EventQueue
from assistant.handled import Handled
from assistant.order_book import OpenOrder
from assistant.telemetry.log import log_to_stdout
from assistant.voice import COMMAND_V1
from assistant.zalo import ORDER_MESSAGE_V1
from tests.fake_event_queue import sample_events
from tests.fake_order_book import FakeOrderBook
from tests.zalo_answer import zalo_answer

EVENTS = [CloudEvent.model_validate(e) for e in sample_events()]
SPOKEN = next(e for e in EVENTS if e.type == COMMAND_V1)
ZALO = next(e for e in EVENTS if e.type == ORDER_MESSAGE_V1)
UNKNOWN = SPOKEN.model_copy(update={"id": "unknown", "type": "intake.fax.page.v1"})

COMMAND = TextPart('{"tool": "kitchen_command", "customer": "Mai", "op": "total", "qty": 4}')
ORDER = zalo_answer("record_order", op="add", qty=2, date=None)
DONE = Handled("done")


class FakeQueue:
    """The event queue, in memory. An event that is taken and not acked stays in `left`, but is not given again."""

    def __init__(self, *events: CloudEvent, error: Exception | None = None, ack_error: Exception | None = None) -> None:
        self.left = list(events)
        self.asked: list[Sequence[str]] = []
        self._ready = list(events)
        self._error = error  # raised by the first consume only
        self._ack_error = ack_error

    def consume(self, queues: Sequence[str]) -> Delivery | None:
        self.asked.append(queues)
        if self._error:
            error, self._error = self._error, None
            raise error
        return Delivery(self._ready.pop(0), seq=1, lease="lease") if self._ready else None

    def ack(self, delivery: Delivery) -> None:
        if self._ack_error:
            raise self._ack_error
        self.left.remove(delivery.event)

    def publish(self, queue: str, event: CloudEvent) -> None:
        raise AssertionError("the worker itself publishes nothing")


@dataclass
class FakeHandler:
    """Says it did `done`, or raises `error`. It keeps what it was given."""

    done: Handled = DONE
    intent: str = "fake"
    version: int = 7
    error: Exception | None = None
    during: Callable[[], None] = lambda: None  # what happens while it handles a decision
    handled: list[str] = field(default_factory=list)  # event ids
    unanswered: list[str] = field(default_factory=list)  # event ids
    traces: list[int] = field(default_factory=list)  # the trace that was current for each decision

    def handle(self, event: CloudEvent, decision: Decision) -> Handled:
        self.during()
        if self.error:
            raise self.error
        self.handled.append(event.id)
        self.traces.append(trace.get_current_span().get_span_context().trace_id)
        return self.done

    def no_answer(self, event: CloudEvent) -> Handled:
        self.unanswered.append(event.id)
        return self.done


class StopWhenIdle(threading.Event):
    """A stop that comes during the first wait, as Ctrl+C would. It keeps how long the worker asked to wait."""

    def __init__(self) -> None:
        super().__init__()
        self.waits: list[float | None] = []

    def wait(self, timeout: float | None = None) -> bool:
        self.waits.append(timeout)
        self.set()
        return True


def model_says(part: TextPart) -> FunctionModel:
    return FunctionModel(lambda messages, info: ModelResponse(parts=[part]))


def model_down() -> FunctionModel:
    def fail(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise RuntimeError("the model is down")

    return FunctionModel(fail)


class OrderBookDown(FakeOrderBook):
    def open_orders(self, customer_id: str, from_day: dt.date, as_of: dt.datetime) -> list[OpenOrder]:
        raise RuntimeError("the order book is down")


def run(
    queue: EventQueue,
    *,
    model: FunctionModel | None = None,
    order_book: FakeOrderBook | None = None,
    voice: FakeHandler | None = None,
    zalo: FakeHandler | None = None,
    stop: threading.Event | None = None,
) -> None:
    """Run the worker on this queue. Everything not given works, and the run ends once the queue is empty."""
    log_to_stdout()  # to the stdout of this test
    handlers = {COMMAND_V1: voice or FakeHandler(), ORDER_MESSAGE_V1: zalo or FakeHandler()}
    worker.run(queue, model or model_says(COMMAND), order_book or FakeOrderBook(), handlers, stop or StopWhenIdle())


def logged(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    """The log lines written since the last call. The command's words and name are in none of them (Q-SEC-4)."""
    out = capsys.readouterr().out
    assert "Mai" not in out and SPOKEN.data["transcript"] not in out
    return [json.loads(line) for line in out.splitlines()]


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_a_waiting_event_is_handled_logged_and_removed(capsys: pytest.CaptureFixture[str]) -> None:
    """Given an event waiting and everything working, when the worker runs, then it asks for spoken commands first,
    logs the event's key, what was decided and what was done in the event's trace, and removes the event: protects
    against an event that is handed out again or cannot be found, and against a chef who waits behind messages."""
    queue, voice = FakeQueue(SPOKEN), FakeHandler()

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


def test_an_empty_queue_makes_the_worker_wait(capsys: pytest.CaptureFixture[str]) -> None:
    """Given an empty queue, when the worker runs, then it logs `no_event` and waits a second: protects against a
    worker that asks the queue again with no pause."""
    stop = StopWhenIdle()

    run(FakeQueue(), stop=stop)

    assert [line["event"] for line in logged(capsys)] == ["no_event"]
    assert stop.waits == [1.0]


def test_each_kind_of_event_goes_to_its_own_handler() -> None:
    """Given a Zalo message, when it is handled, then only the Zalo handler gets its decision: protects against a
    decision carried out by the wrong kind's rules."""
    zalo, voice = FakeHandler(), FakeHandler()

    run(FakeQueue(ZALO), model=model_says(ORDER), zalo=zalo, voice=voice)

    assert (zalo.handled, voice.handled) == ([ZALO.id], [])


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
    queue = FakeQueue(SPOKEN, error=httpx2.ReadError("Connection reset by peer"))

    run(queue)

    lines = logged(capsys)
    assert [line["event"] for line in lines] == ["take_failed", "event_handled", "no_event"]
    assert lines[0]["error"] == "ReadError"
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
    assert (failed["event"], failed["error"]) == ("take_failed", error)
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
    assert queue.left == []


def test_a_model_that_is_down_stops_the_run_and_keeps_the_event() -> None:
    """Given a model that cannot be asked, when the worker runs, then it stops and the event is not removed: protects a
    chef's command from being lost in an outage."""
    queue = FakeQueue(SPOKEN)

    with pytest.raises(RuntimeError, match="the model is down"):
        run(queue, model=model_down())

    assert queue.left == [SPOKEN]


def test_an_order_book_that_is_down_stops_the_run_and_keeps_the_event() -> None:
    """Given an order book that cannot be read, when the worker runs on a Zalo message, then it stops and the message
    is not removed: protects an order from being lost in an outage."""
    queue = FakeQueue(ZALO)

    with pytest.raises(RuntimeError, match="the order book is down"):
        run(queue, model=model_says(ORDER), order_book=OrderBookDown())

    assert queue.left == [ZALO]


def test_a_handler_that_fails_stops_the_run_and_keeps_the_event(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a handler that cannot carry out the decision, when the worker runs, then it logs the event's key, stops,
    and the event is not removed: protects an order from being acked before it is saved, and the owner from a stop that
    does not say which event caused it."""
    queue = FakeQueue(SPOKEN)

    with pytest.raises(RuntimeError, match="not saved"):
        run(queue, voice=FakeHandler(error=RuntimeError("not saved")))

    [line] = logged(capsys)
    assert (line["event"], line["key"], line["error"]) == ("event_not_handled", SPOKEN.id, "RuntimeError")
    assert queue.left == [SPOKEN]


def test_a_connection_dropped_in_a_handler_stops_the_run_and_keeps_the_event() -> None:
    """Given a handler whose call is cut off, when the worker runs, then it stops and the event is not removed: protects
    against a retry meant for the queue that hides an order that may not be saved."""
    queue = FakeQueue(SPOKEN)

    with pytest.raises(httpx2.ReadError):
        run(queue, voice=FakeHandler(error=httpx2.ReadError("Connection reset by peer")))

    assert queue.left == [SPOKEN]


def test_a_connection_dropped_in_an_ack_stops_the_run() -> None:
    """Given a queue that drops the connection on the ack, when the worker runs, then it stops after the event is
    handled once and takes no other: protects against a run that goes on when it cannot tell whether the event was
    removed."""
    queue, voice = FakeQueue(SPOKEN, ack_error=httpx2.ReadError("Connection reset by peer")), FakeHandler()

    with pytest.raises(httpx2.ReadError):
        run(queue, voice=voice)

    assert voice.handled == [SPOKEN.id]
    assert len(queue.asked) == 1
