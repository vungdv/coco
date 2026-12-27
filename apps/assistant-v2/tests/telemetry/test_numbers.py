"""The Assistant's numbers: names, units and labels, and what moves them (docs/specs/monitoring/2.design.md). The worker
runs with the real handlers and the real HTTP clients; the two APIs are stand-ins behind the transport."""

import datetime as dt
import json
import random
import socket
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx2
import pytest
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader, Metric, MetricReader, PeriodicExportingMetricReader
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant import cli, worker
from assistant.adapters.event_queue import EventQueueClient
from assistant.adapters.order_book import OrderBookClient
from assistant.decision import Blocked, Decision, IgnoreMessage, KitchenCommand, NotACommand, RecordOrder
from assistant.failures import Unavailable
from assistant.handled import Handled, Outcome
from assistant.order_book import AppliedLine
from assistant.preorder import ZALO_MESSAGE_V1
from assistant.preorder.handler import PreorderHandler
from assistant.shutdown import Shutdown
from assistant.telemetry.numbers import AssistantNumbers
from assistant.voice import COMMAND_V1
from assistant.voice.handler import VoiceHandler
from tests.fake_event_queue import API_KEY, SUPABASE_URL, FakeEventQueueApi
from tests.fake_order_book import FakeOrderBook
from tests.preorder_answer import preorder_answer
from tests.voice.spoken_command import DEADLINE, REPLIES, spoken_command

TEXT, SENDER, CUSTOMER, KEY = "mai cho chị 2 phần", "Chị Thảo", "zalo:7351", "g8209/1797820200001_1"
WRITTEN = dt.datetime.fromisoformat("2026-12-21T09:30:00+07:00")
START = WRITTEN.timestamp() + 5  # the Unix time when the run starts: 5 s after the message was written
MESSAGE: dict[str, Any] = {
    "specversion": "1.0",
    "id": KEY,
    "source": "/channels/zalo/g8209",
    "type": ZALO_MESSAGE_V1,
    "time": WRITTEN.isoformat(),
    "subject": CUSTOMER,
    "data": {"text": TEXT, "sender": SENDER, "is_self": False, "chat": {"kind": "private", "name": SENDER}},
}
SPOKEN = spoken_command().model_dump(mode="json", exclude_none=True)
ADD_2 = preorder_answer("record_order", op="add", qty=2, date=None)
SET_4 = TextPart('{"tool": "kitchen_command", "customer": "Lê Hương", "op": "total", "qty": 4}')

OUTCOMES, DURATION, TRIES = "bep.input.outcomes", "bep.input.duration", "messaging.process.duration"
CALLS, PROGRESS = "http.client.request.duration", "bep.assistant.last_progress.time"


class OrderApi:
    """Stores a line the first time and says it is a replay after that. First it gives each of `failures`: a status, or
    an error of the connection."""

    def __init__(self, *failures: int | Exception) -> None:
        self.failures = list(failures)
        self.lines: set[str] = set()

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if self.failures:
            failure = self.failures.pop(0)
            if isinstance(failure, Exception):
                raise failure
            return httpx2.Response(failure, json={"title": "Error", "status": failure, "detail": TEXT})
        if request.method == "GET":
            return httpx2.Response(200, json={"orders": []})
        line = json.loads(request.content)
        known = line["external_id"] in self.lines
        self.lines.add(line["external_id"])
        order = {
            "id": "o1",
            "delivery_date": line["delivery_date"],
            "quantity": 2,
            "line": {"op": line["op"], "quantity": 2},
        }
        return httpx2.Response(200 if known else 201, json=order)


class Rig:
    """The worker as the command wires it. Its clock moves only while it waits, by the time it asked to wait."""

    def __init__(self, *events: dict[str, Any], order_api: OrderApi | None = None, reader: Any = None) -> None:
        self.now = START
        self.queue = FakeEventQueueApi()
        for event in events:
            self.queue.publish("inbox.voice" if event["type"] == COMMAND_V1 else "inbox.zalo", event)
        self.order_api = order_api or OrderApi()
        self.reader: MetricReader = reader or InMemoryMetricReader()
        self.meters = MeterProvider(metric_readers=[self.reader])
        self.during_wait: Callable[[], None] = lambda: None

    def run(self, answer: Callable[[list[ModelMessage], AgentInfo], ModelResponse] | TextPart = ADD_2) -> None:
        """Run the worker until its queue is empty."""
        rig = self

        class Stop(threading.Event):
            def wait(self, timeout: float | None = None) -> bool:
                rig.during_wait()
                rig.now += timeout or 0
                if timeout == worker.IDLE_SECONDS:
                    self.set()
                return self.is_set()

        meter = self.meters.get_meter("assistant")
        queue = EventQueueClient(SUPABASE_URL, API_KEY, http=self.queue.client(), meter=meter)
        http = httpx2.Client(transport=httpx2.MockTransport(self.order_api))
        book = OrderBookClient(SUPABASE_URL, API_KEY, http=http, meter=meter)
        handlers: dict[str, worker.DecisionHandler] = {
            ZALO_MESSAGE_V1: PreorderHandler(book),
            COMMAND_V1: VoiceHandler(book, queue, clock=lambda: DEADLINE - 100),
        }
        model = FunctionModel(
            (lambda messages, info: ModelResponse(parts=[answer])) if isinstance(answer, TextPart) else answer
        )
        worker.run(queue, model, book, handlers, Stop(), AssistantNumbers(meter, clock=lambda: rig.now))

    def metrics(self) -> dict[str, Metric]:
        assert isinstance(self.reader, InMemoryMetricReader)
        data = self.reader.get_metrics_data()
        if data is None:
            return {}
        return {m.name: m for r in data.resource_metrics for s in r.scope_metrics for m in s.metrics}

    def points(self, name: str) -> list[Any]:
        metric = self.metrics().get(name)
        return list(metric.data.data_points) if metric else []

    def outcomes(self) -> dict[tuple[str, ...], float]:
        """The inputs counted, by channel, status, reason and line, without the zeros."""
        labels = ("channel", "status", "reason", "line")
        return {tuple(p.attributes[k] for k in labels): p.value for p in self.points(OUTCOMES) if p.value}

    def tries(self) -> dict[str | None, int]:
        """Tries by `error.type`; None is a try that handled its input."""
        return {p.attributes.get("error.type"): p.count for p in self.points(TRIES)}

    def calls(self) -> dict[tuple[Any, ...], int]:
        labels = ("http.request.method", "url.template", "http.response.status_code", "error.type")
        return {tuple(p.attributes.get(k) for k in labels): p.count for p in self.points(CALLS)}


@pytest.fixture(autouse=True)
def longest_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(random, "uniform", lambda low, high: high)


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_every_number_has_its_name_unit_and_labels() -> None:
    """Given a Zalo order, when it is handled, then each number has the name, unit and labels of the contract: protects
    the dashboard and its alerts from a renamed number, which leaves them empty without anyone noticing."""
    rig = Rig(MESSAGE)

    rig.run()

    metrics = rig.metrics()
    assert {name: m.unit for name, m in metrics.items()} == {
        PROGRESS: "s",
        OUTCOMES: "{input}",
        DURATION: "s",
        TRIES: "s",
        CALLS: "s",
    }
    labels = {name: {frozenset(p.attributes) for p in m.data.data_points} for name, m in metrics.items()}
    messaging = {"messaging.system.name", "messaging.operation.name", "messaging.destination.name"}
    http = {"url.template", "server.address", "server.port", "http.request.method", "http.response.status_code"}
    assert labels == {
        PROGRESS: {frozenset()},
        OUTCOMES: {frozenset({"channel", "status", "reason", "line"})},
        DURATION: {frozenset({"channel", "status", "line"})},
        TRIES: {frozenset(messaging)},
        CALLS: {frozenset(http)},
    }


def test_an_order_is_counted_once_with_the_time_since_it_was_written() -> None:
    """Given a message written 5 s ago, when it becomes an order, then one input and one try are counted, its time is
    5 s and a bucket ends at exactly 600 s (monitoring 2.2, 3.1): protects the intake target, which is read from that
    bucket, and the count of orders."""
    rig = Rig(MESSAGE)

    rig.run()

    assert rig.outcomes() == {("zalo", "done", "", "order"): 1}
    [duration] = rig.points(DURATION)
    assert dict(duration.attributes) == {"channel": "zalo", "status": "done", "line": "order"}
    assert (duration.count, duration.sum) == (1, 5)
    assert 600 in duration.explicit_bounds
    [tried] = rig.points(TRIES)
    assert (tried.count, tried.attributes["messaging.destination.name"]) == (1, "inbox.zalo")
    assert tried.attributes["messaging.operation.name"] == "process"


def test_a_spoken_command_and_a_note_are_counted_apart_from_zalo_orders() -> None:
    """Given a spoken command and a message that is a wish, when both are handled, then each is counted under its own
    channel and line (monitoring 2.1, 2.3): protects the owner from notes that look like orders."""
    rig = Rig(SPOKEN, MESSAGE)

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        zalo = "Zalo group" in (info.instructions or "")
        return ModelResponse(parts=[preorder_answer("ignore_message", reason="chat") if zalo else SET_4])

    rig.run(answer)

    assert rig.outcomes() == {("voice", "done", "", "order"): 1, ("zalo", "done", "chat", "note"): 1}


def test_each_call_to_supabase_is_timed_under_its_fixed_path() -> None:
    """Given a spoken command and a Zalo order, when they are handled, then each call to the order book and to the event
    queue is counted by its path, method and status, on the project's host (monitoring 3.3): protects the time per step
    from mixing the two APIs, which share one host."""
    rig = Rig(SPOKEN, MESSAGE)

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[ADD_2 if "Zalo group" in (info.instructions or "") else SET_4])

    rig.run(answer)

    assert rig.calls() == {
        ("POST", "/functions/v1/event-queue/consume", 200, None): 2,
        ("POST", "/functions/v1/event-queue/consume", 204, None): 1,
        ("POST", "/functions/v1/event-queue/publish", 201, None): 1,
        ("POST", "/functions/v1/event-queue/ack", 204, None): 2,
        ("GET", "/functions/v1/orders", 200, None): 1,
        ("POST", "/functions/v1/orders", 201, None): 2,
    }
    hosts = {(p.attributes["server.address"], p.attributes["server.port"]) for p in rig.points(CALLS)}
    assert hosts == {("supabase.test", 80)}


# --- zeros at the start -----------------------------------------------------------------------------------------------


def test_a_start_sends_every_outcome_as_zero() -> None:
    """Given an empty queue, when the worker starts, then each outcome of each channel is sent as zero, and no time and
    no try is (monitoring 2.7): protects the first failure from going uncounted, and a quiet hour from looking like
    missing data."""
    rig = Rig()

    rig.run()

    points = rig.points(OUTCOMES)
    assert {p.value for p in points} == {0}
    sent = {(p.attributes["channel"], p.attributes["status"], p.attributes["reason"]) for p in points}
    assert {
        ("zalo", "done", ""),
        ("zalo", "failed", "no usable answer"),
        ("zalo", "not_applied", "conflict"),
        ("zalo", "skipped", "other chat"),
        ("voice", "failed", "result_unknown"),
        ("voice", "not_applied", "no_open_order"),
        ("unknown", "failed", "unknown type"),
    } <= sent
    assert not rig.metrics().keys() & {DURATION, TRIES}


PREORDER_DECISIONS: list[Decision] = [
    RecordOrder("add", 2),
    RecordOrder("cancel"),
    RecordOrder("note"),
    RecordOrder("add", 2, multiple_orders=True),
    *(IgnoreMessage(r) for r in ("chat", "question", "receipt", "thanks", "past", "several", "other")),
    IgnoreMessage("other chat"),
    IgnoreMessage("no sender"),
    *(Blocked(r) for r in ("injection", "past day", "invalid date", "several dates", "beyond horizon")),
    *(Blocked(r) for r in ("unclear change", "bad quantity")),
]


@pytest.mark.parametrize("own", [False, True], ids=["customer", "shop"])
@pytest.mark.parametrize("words", [TEXT, " "], ids=["words", "no words"])
@pytest.mark.parametrize("decision", PREORDER_DECISIONS, ids=str)
def test_every_outcome_of_a_zalo_message_is_known_at_the_start(decision: Decision, words: str, own: bool) -> None:
    """Given any decision about a message, when it is handled, and handled again, then both outcomes are in the list
    that is sent as zero (monitoring 2.7): protects against a new reason that nobody added to the list, whose first
    case would go uncounted."""
    handler = PreorderHandler(FakeOrderBook())
    event = worker.CloudEvent.model_validate(
        MESSAGE | {"subject": None if own else CUSTOMER, "data": MESSAGE["data"] | {"text": words, "is_self": own}}
    )

    outcomes = [handler.handle(event, decision).outcome for _ in range(2)]

    assert set(outcomes) <= set(handler.outcomes)
    assert handler.no_answer(event).outcome in handler.outcomes


@pytest.mark.parametrize(
    "decision",
    [
        KitchenCommand("Lê Hương", "total", 4),
        KitchenCommand("Lê Hương", "cancel"),
        KitchenCommand("Hương", "add", 1),
        KitchenCommand("Tuấn", "reduce", 1),
        NotACommand("unclear"),
        Blocked("name not said"),
    ],
    ids=str,
)
@pytest.mark.parametrize("left", [100, -1], ids=["in time", "late"])
def test_every_outcome_of_a_spoken_command_is_known_at_the_start(decision: Decision, left: float) -> None:
    """The same for a spoken command, in time and past its deadline (monitoring 2.7)."""
    queue = EventQueueClient(SUPABASE_URL, API_KEY, http=FakeEventQueueApi().client())
    handler = VoiceHandler(FakeOrderBook(), queue, clock=lambda: DEADLINE - left)

    outcomes = [handler.handle(spoken_command(), decision).outcome for _ in range(2)]

    assert set(outcomes) <= set(handler.outcomes)
    invalid = spoken_command().model_copy(update={"data": {}})
    assert {handler.no_answer(e).outcome for e in (spoken_command(), invalid)} <= set(handler.outcomes)


# --- edge cases -------------------------------------------------------------------------------------------------------


def test_a_message_read_again_is_a_replay_and_not_a_second_order() -> None:
    """Given a message that is in the queue twice, when both are handled, then one order and one replay are counted, and
    the replay's time is apart from the order's (monitoring 2.4): protects the owner from a second order that does not
    exist, and the times from a message that looks an hour late after a restart."""
    rig = Rig(MESSAGE, MESSAGE)

    rig.run()

    assert rig.outcomes() == {("zalo", "done", "", "order"): 1, ("zalo", "done", "", "replay"): 1}
    assert {p.attributes["line"]: p.count for p in rig.points(DURATION)} == {"order": 1, "replay": 1}


@pytest.mark.parametrize(
    ("applied", "line"),
    [
        (AppliedLine("stored", op="add"), "order"),
        (AppliedLine("stored", op="cancel"), "order"),
        (AppliedLine("stored", op="note"), "note"),
        (AppliedLine("replay", op="note"), "replay"),
        (AppliedLine("conflict"), "none"),
        (AppliedLine("not applied"), "none"),
        (None, "none"),
    ],
)
def test_the_line_says_what_the_input_left_in_the_order_book(applied: AppliedLine | None, line: str) -> None:
    """Given each answer of the order book, then `line` is an order, a note, a replay or none (monitoring 2.3, 2.4):
    protects the two counts of orders and notes from each other."""
    assert Handled("done", applied=applied).outcome == Outcome("done", None, line)  # type: ignore[arg-type]


def test_an_event_of_an_unknown_type_is_counted_without_its_type() -> None:
    """Given an event of a type the Assistant does not read, with no time, when it is handled, then it is a failed input
    of an unknown channel with no time, and its type is no label (monitoring 5.1): protects the numbers from a label
    that comes from an event."""
    fax = {k: v for k, v in MESSAGE.items() if k != "time"} | {"type": "intake.fax.page.v1"}
    rig = Rig(fax)

    rig.run()

    assert rig.outcomes() == {("unknown", "failed", "unknown type", "none"): 1}
    assert rig.points(DURATION) == []
    assert "fax" not in str(rig.metrics())


def test_a_message_from_a_clock_that_is_ahead_took_no_time() -> None:
    """Given a message written, by its own clock, after now, when it is handled, then it counts with a time of 0:
    protects the count of the times, which drops a time below zero."""
    rig = Rig(MESSAGE)
    rig.now = START - 60

    rig.run()

    [duration] = rig.points(DURATION)
    assert (duration.count, duration.sum) == (1, 0)


# --- error conditions -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "error_type", "call"),
    [
        (503, "order_book.http_503", (503, "503")),
        (422, "order_book.http_422", (422, "422")),
        (500, "order_book.http_500", (500, "500")),
        (httpx2.ReadTimeout(TEXT), "order_book.timeout", (None, "ReadTimeout")),
        (httpx2.ConnectError(TEXT), "order_book.no_connection", (None, "ConnectError")),
        (httpx2.ReadError(TEXT), "order_book.connection_lost", (None, "ReadError")),
    ],
    ids=str,
)
def test_a_failed_try_is_counted_by_its_part_and_failure(
    failure: int | Exception, error_type: str, call: tuple[int | None, str]
) -> None:
    """Given an order book that fails once, when the message is tried again and handled, then one failed try is counted
    with the part and the failure, the call with its status or error, and one input (monitoring 3.2): protects the
    developer from outages that all look the same, and a failed try from counting as a failed input."""
    rig = Rig(MESSAGE, order_api=OrderApi(failure))

    rig.run()

    assert rig.tries() == {error_type: 1, None: 1}
    assert rig.calls()["GET", "/functions/v1/orders", *call] == 1
    assert rig.outcomes() == {("zalo", "done", "", "order"): 1}


@pytest.mark.parametrize(
    ("error", "error_type"),
    [
        (Unavailable("model: no connection", "model.no_connection"), "model.no_connection"),
        (Unavailable(TEXT), "Unavailable"),
        (KeyError(TEXT), "KeyError"),
    ],
    ids=["known", "failure with no label", "unknown"],
)
def test_an_error_that_is_not_known_is_counted_by_its_class(error: Exception, error_type: str) -> None:
    """Given a model that fails once, when the message is tried again, then the failed try has the failure's own label,
    or else the name of the error's class and never its message (monitoring 3.2, 5.1): protects the count from an error
    of a new component, and the customer's words."""
    rig, errors = Rig(MESSAGE), [error]

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if errors:
            raise errors.pop()
        return ModelResponse(parts=[ADD_2])

    rig.run(answer)

    assert rig.tries() == {error_type: 1, None: 1}
    assert TEXT not in str(rig.metrics())


def test_an_answer_the_queue_does_not_take_is_the_event_queues_failure() -> None:
    """Given a queue that refuses the chef's answer once, when the command is tried again, then the failed try names the
    event queue, and the command counts as a replay, as its line was saved the first time (monitoring 3.2, 2.4)."""
    rig, refused = Rig(SPOKEN), [503]
    handle = rig.queue._handle

    def refuse_once(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/publish") and refused:
            return httpx2.Response(refused.pop())
        return handle(request)

    rig.queue._handle = refuse_once  # type: ignore[method-assign]
    rig.run(SET_4)

    assert rig.tries() == {"event_queue.http_503": 1, None: 1}
    assert rig.outcomes() == {("voice", "done", "", "replay"): 1}


# --- progress ---------------------------------------------------------------------------------------------------------


def test_an_assistant_that_waits_out_an_outage_still_makes_progress() -> None:
    """Given an order book that is down for 9 tries, when the worker waits longer and longer, then each wait begins with
    a fresh time, and none is over a minute (monitoring 1.3, 4.2): protects the owner from "Assistant stopped" while it
    only waits for the order book."""
    rig = Rig(MESSAGE, order_api=OrderApi(*[503] * 9))
    ages: list[float] = []
    rig.during_wait = lambda: ages.append(rig.now - rig.points(PROGRESS)[0].value)
    started = rig.now

    rig.run()

    assert ages == [0] * 10  # nine waits for the order book, and one for the next event
    assert rig.now - started > 180  # longer than the limit after which monitoring calls the Assistant stopped


@pytest.mark.parametrize("path", ["consume", "ack"])
def test_an_assistant_that_cannot_reach_the_queue_still_makes_progress(path: str) -> None:
    """Given a queue that fails 3 times to give or remove an event, when the worker waits, then each wait begins with a
    fresh time (monitoring 1.3): the queue has a tile and an alert of its own."""
    rig, left = Rig(MESSAGE), [503] * 3
    handle = rig.queue._handle

    def fail(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(left.pop()) if left and request.url.path.endswith(path) else handle(request)

    rig.queue._handle = fail  # type: ignore[method-assign]
    ages: list[float] = []
    rig.during_wait = lambda: ages.append(rig.now - rig.points(PROGRESS)[0].value)

    rig.run()

    assert ages == [0] * 4
    assert rig.calls()["POST", f"/functions/v1/event-queue/{path}", 503, "503"] == 3


# --- privacy, a missing collector, wiring -----------------------------------------------------------------------------


def test_no_number_holds_a_customers_words_name_or_key() -> None:
    """Given a message and a command that fail once and are then handled, when the numbers are read, then no label, name
    or exemplar holds their words, a name, a customer's id, an event's key or the chef's queue (monitoring 5.1): the
    address of a read names the customer, so it is where one would get in."""
    rig = Rig(SPOKEN, MESSAGE, order_api=OrderApi(503))

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[ADD_2 if "Zalo group" in (info.instructions or "") else SET_4])

    rig.run(answer)

    sent = str(rig.metrics())
    assert "/functions/v1/orders" in sent
    for secret in (TEXT, "Thảo", "7351", "g8209", "Hương", "2026-12-21", REPLIES, API_KEY):
        assert secret not in sent


@pytest.fixture(params=["refuses", "never answers"])
def broken_collector(request: pytest.FixtureRequest) -> Iterator[str]:
    with socket.create_server(("127.0.0.1", 0)) as server:  # it takes a connection, and never reads it
        address = f"http://127.0.0.1:{server.getsockname()[1]}/v1/metrics"
        if request.param == "refuses":
            server.close()
        yield address


def test_a_collector_that_cannot_be_reached_stops_and_delays_nothing(broken_collector: str) -> None:
    """Given a collector that refuses each export or never answers it, and an export under way all the time, when the
    worker runs, then the order is saved and the event removed without waiting for it (monitoring 5.2): protects the
    shop's orders from the monitoring."""
    exporter = OTLPMetricExporter(endpoint=broken_collector, timeout=3)
    rig = Rig(MESSAGE, reader=PeriodicExportingMetricReader(exporter, export_interval_millis=10))
    rig.meters.get_meter("test").create_counter("test").add(1)  # so there is something to send before the run
    time.sleep(0.2)
    started = time.monotonic()

    rig.run()

    assert time.monotonic() - started < 2.5
    assert rig.order_api.lines == {KEY}
    assert rig.queue.queues["inbox.zalo"] == []
    rig.meters.shutdown(timeout_millis=100)


def test_the_command_connects_the_worker_and_both_clients_to_the_numbers(
    monkeypatch: pytest.MonkeyPatch, collector: dict[str, bytes]
) -> None:
    """Given a message waiting, when the command itself runs, then the numbers of the worker, the queue and the order
    book all reach the collector: protects against parts that are each tested alone and that `main` never connects."""
    rig = Rig(MESSAGE)
    transport = httpx2.MockTransport(
        lambda r: rig.order_api(r) if r.url.path.endswith("/orders") else rig.queue._handle(r)
    )
    client = httpx2.Client
    monkeypatch.setattr(httpx2, "Client", lambda **settings: client(transport=transport))
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    monkeypatch.setenv("SUPABASE_API_KEY", API_KEY)
    monkeypatch.setenv("PYDANTIC_AI_NO_VERSION_CHECK", "1")  # so that it is put back after the test
    monkeypatch.setattr(cli, "ollama_model", lambda *args: FunctionModel(lambda m, i: ModelResponse(parts=[ADD_2])))
    stopping = Shutdown()
    monkeypatch.setattr(stopping.stop, "wait", lambda timeout=None: stopping.stop.set() or True)
    monkeypatch.setattr(cli, "Shutdown", lambda: stopping)

    cli.main()

    sent = collector["/v1/metrics"]
    for name in (OUTCOMES, DURATION, TRIES, CALLS, PROGRESS, "/functions/v1/orders", "/functions/v1/event-queue/ack"):
        assert name.encode() in sent
    assert TEXT.encode() not in sent and b"7351" not in sent
