import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from opentelemetry import trace
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant import worker
from assistant.adapters.event_queue import EventQueueClient
from assistant.decision import Decision
from assistant.event import CloudEvent
from assistant.order_book import AppliedLine, OrderLine
from assistant.turn import question
from assistant.voice import COMMAND_V1
from assistant.voice.handler import VoiceHandler
from assistant.zalo import ORDER_MESSAGE_V1
from assistant.zalo.handler import ZaloHandler
from tests.fake_event_queue import API_KEY, SUPABASE_URL, FakeEventQueueApi, events_of
from tests.fake_order_book import FakeOrderBook
from tests.zalo_answer import zalo_answer

SAMPLE = Path(__file__).resolve().parent / "data" / "input.jsonl"
EVENTS = events_of(SAMPLE)
SPOKEN = next(e for e in EVENTS if e["type"] == COMMAND_V1)
ZALO = next(e for e in EVENTS if e["type"] == ORDER_MESSAGE_V1 and e["data"].get("text", "").strip())
ADD_2 = zalo_answer("record_order", op="add", qty=2, date=None)
COMMAND = TextPart('{"tool": "kitchen_command", "customer": "Mai", "op": "total", "qty": 4}')
DECIDED = "record_order: op=add qty=2 date=2026-12-22 note=None multiple_orders=False"


@dataclass
class Recording:
    """The handler of one kind of event: it keeps each decision it is given, with the trace that was current, and says
    it did `done`."""

    done: str | None = "done"
    decisions: list[tuple[str, Decision, int]] = field(default_factory=list)
    unanswered: list[str] = field(default_factory=list)

    def handle(self, event: CloudEvent, decision: Decision) -> str | None:
        self.decisions.append((event.id, decision, trace.get_current_span().get_span_context().trace_id))
        return self.done

    def no_answer(self, event: CloudEvent) -> str | None:
        self.unanswered.append(event.id)
        return self.done


def run_one(
    event: dict[str, Any], part: TextPart, zalo: Recording, voice: Recording | None = None
) -> FakeEventQueueApi:
    """Run the worker on a queue that holds only this event, with a model that gives this answer and these handlers for
    each kind. Returns the queue, to check what is left in it."""
    api = queue_of([event])
    model = FunctionModel(lambda messages, info: ModelResponse(parts=[part]))
    run_with(api, model, {ORDER_MESSAGE_V1: zalo, COMMAND_V1: voice or Recording()})
    return api


def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """The model's answer: an order for a Zalo message, a command for a spoken one."""
    if is_zalo(info):
        return ModelResponse(parts=[zalo_answer("record_order", op="add", qty=2, date="2026-12-30")])
    return ModelResponse(parts=[TextPart('{"tool": "kitchen_command", "customer": "Mai", "op": "total", "qty": 4}')])


def is_zalo(info: AgentInfo) -> bool:
    """Whether the turn reads a Zalo message: its instructions name the Zalo group."""
    return "Zalo group" in (info.instructions or "")


def queue_of(events: list[dict[str, Any]]) -> FakeEventQueueApi:
    """These events, each in its channel's inbox, behind a fake Event Queue API."""
    api = FakeEventQueueApi()
    for event in events:
        api.publish("inbox.voice" if event["type"] == COMMAND_V1 else "inbox.zalo", event)
    return api


@pytest.fixture
def api() -> FakeEventQueueApi:
    """The sample events, each in its channel's inbox, behind a fake Event Queue API."""
    return queue_of(EVENTS)


def run(api: FakeEventQueueApi, model: FunctionModel, order_book: FakeOrderBook | None = None) -> None:
    """Run the worker on the fake API with this model and the real handlers of each kind, on this order book."""
    book = order_book or FakeOrderBook()
    with EventQueueClient(SUPABASE_URL, API_KEY, http=api.client()) as queue:
        in_time = VoiceHandler(book, queue, clock=lambda: 0.0)  # before every sample command's deadline
        worker.run(queue, model, book, {ORDER_MESSAGE_V1: ZaloHandler(book), COMMAND_V1: in_time}, StopWhenIdle())


def inboxes_are_empty(api: FakeEventQueueApi) -> bool:
    return all(api.queues.get(name, []) == [] for name in worker.INBOXES)


def run_with(
    api: FakeEventQueueApi,
    model: FunctionModel,
    handlers: Mapping[str, worker.DecisionHandler],
    order_book: FakeOrderBook | None = None,
) -> None:
    """Run the worker on the fake API, through the real queue client, with this model, these handlers and this order
    book, which the turn reads. The run ends at its first wait, once the queue is empty."""
    with EventQueueClient(SUPABASE_URL, API_KEY, http=api.client()) as queue:
        worker.run(queue, model, order_book or FakeOrderBook(), handlers, StopWhenIdle())


class StopWhenIdle(threading.Event):
    """A stop that comes during the first wait, as Ctrl+C would; the wait it ends returns at once."""

    def wait(self, timeout: float | None = None) -> bool:
        self.set()
        return True


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_the_worker_prints_a_line_for_each_waiting_event_and_removes_it(
    api: FakeEventQueueApi, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given spoken commands and Zalo messages waiting in the queue, when the worker runs, then it prints one line for
    each, the spoken commands first, says which were blocked, and leaves the queue empty: protects against a run that
    decides and shows nothing, makes the chef wait behind messages, or hands the same event out again."""
    run(api, FunctionModel(answer))

    printed = capsys.readouterr().out.splitlines()
    assert len(printed) == len(events_of(SAMPLE)) + 1
    assert printed[:2] == [
        "kitchen_command: customer='Mai' op=total qty=4 -> stored: date=2026-12-21 total=4 op=add, answered done",
        "blocked: reason=name not said date=None -> answered failed: not_understood",
    ]
    assert printed[7] == (
        "record_order: op=add qty=2 date=2026-12-22 note=None multiple_orders=False"
        " -> stored: date=2026-12-22 total=2 op=add"
    )
    assert inboxes_are_empty(api)


def test_with_no_event_waiting_the_worker_prints_no_event_waits_and_takes_the_next_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Given an empty queue, when the worker runs and a spoken command arrives during its wait, then it prints
    "no event", waits a second, and then handles the command: protects against a worker that exits once the queue is
    empty, or asks the queue again with no pause."""
    api = queue_of([])
    waits: list[float | None] = []

    class ArrivesDuringTheFirstWait(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            waits.append(timeout)
            if len(waits) == 1:
                api.publish("inbox.voice", SPOKEN)
                return False
            self.set()
            return True

    model = FunctionModel(lambda messages, info: ModelResponse(parts=[COMMAND]))
    with EventQueueClient(SUPABASE_URL, API_KEY, http=api.client()) as queue:
        worker.run(queue, model, FakeOrderBook(), {COMMAND_V1: Recording(done=None)}, ArrivesDuringTheFirstWait())

    assert capsys.readouterr().out.splitlines() == [
        "no event",
        "kitchen_command: customer='Mai' op=total qty=4",
        "no event",
    ]
    assert waits == [worker.IDLE_SECONDS, worker.IDLE_SECONDS] == [1.0, 1.0]
    assert inboxes_are_empty(api)


def test_the_sample_events_are_events_the_agent_can_read() -> None:
    """Given the sample file in this repo, when each line is read as an event, then the agent can read every one, and
    both Zalo messages and spoken commands are there: protects the tests above against a sample the agent refuses."""
    events = [CloudEvent.model_validate(e) for e in events_of(SAMPLE)]

    assert all(question(e) for e in events)
    assert {e.type for e in events} == {ORDER_MESSAGE_V1, COMMAND_V1}


def test_the_decision_goes_to_the_handler_of_its_kind_and_both_are_printed(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a Zalo message the model reads as an order, when it is handled, then the Zalo handler gets the decision as
    the guard left it, and the printed line says what was decided and what was done: protects against a decision that
    is shown but never carried out, or carried out by the wrong kind's rules."""
    zalo, voice = Recording("stored"), Recording()

    run_one(ZALO, ADD_2, zalo, voice)

    assert [(event_id, str(decision)) for event_id, decision, _ in zalo.decisions] == [(ZALO["id"], DECIDED)]
    assert voice.decisions == []
    assert capsys.readouterr().out.splitlines() == [f"{DECIDED} -> stored", "no event"]


def test_a_decision_nothing_is_done_with_is_printed_alone(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a spoken command whose handler does nothing with it, when it is handled, then only the decision is printed:
    protects against a line that says something was done when nothing was."""
    voice = Recording(done=None)

    run_one(SPOKEN, COMMAND, Recording(), voice)

    assert capsys.readouterr().out.splitlines() == ["kitchen_command: customer='Mai' op=total qty=4", "no event"]
    assert len(voice.decisions) == 1


def test_the_decision_is_carried_out_in_the_events_trace() -> None:
    """Given an event with a trace, when its decision is carried out, then that trace is current: protects against a
    call to the order book that cannot be found from the event."""
    zalo = Recording()

    run_one(ZALO, ADD_2, zalo)

    assert f"{zalo.decisions[0][2]:032x}" == ZALO["traceparent"].split("-")[1]


# --- shutdown ---------------------------------------------------------------------------------------------------------


def test_a_stop_during_an_event_ends_the_run_after_that_event_is_acked(capsys: pytest.CaptureFixture[str]) -> None:
    """Given two spoken commands waiting, when the stop comes while the first is handled, then the first is printed and
    removed, the second is left for the next start, and the run ends without waiting: protects against a stop that
    drops the event in hand, or that works through the whole queue before it stops."""
    second = SPOKEN | {"id": "second"}
    api = queue_of([SPOKEN, second])
    stop = threading.Event()

    class StopsTheRun(Recording):
        def handle(self, event: CloudEvent, decision: Decision) -> str | None:
            stop.set()  # as the signal handler does, between two lines of the worker
            return super().handle(event, decision)

    model = FunctionModel(lambda messages, info: ModelResponse(parts=[COMMAND]))
    with EventQueueClient(SUPABASE_URL, API_KEY, http=api.client()) as queue:
        worker.run(queue, model, FakeOrderBook(), {COMMAND_V1: StopsTheRun(done=None)}, stop)

    assert capsys.readouterr().out.splitlines() == ["kitchen_command: customer='Mai' op=total qty=4"]
    assert [row["event"]["id"] for row in api.queues["inbox.voice"]] == ["second"]


def test_a_stop_before_the_run_takes_no_event(api: FakeEventQueueApi, capsys: pytest.CaptureFixture[str]) -> None:
    """Given a stop that came during setup, when the worker runs, then it takes no event: protects against handling an
    event after the user asked to stop."""
    stop = threading.Event()
    stop.set()
    waiting = {name: len(rows) for name, rows in api.queues.items()}

    with EventQueueClient(SUPABASE_URL, API_KEY, http=api.client()) as queue:
        worker.run(queue, FunctionModel(answer), FakeOrderBook(), {}, stop)

    assert capsys.readouterr().out == ""
    assert {name: len(rows) for name, rows in api.queues.items()} == waiting
    assert all(row["lease"] is None for rows in api.queues.values() for row in rows)


# --- error conditions -------------------------------------------------------------------------------------------------


def test_an_answer_that_is_no_decision_is_printed_and_the_run_goes_on(
    api: FakeEventQueueApi, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given a model that answers Zalo messages in plain text instead of in the JSON schema, when the worker runs, then
    each gets "no usable answer" as the evals grade it, is removed, and the events behind it are still decided: protects
    the queue from a message the model never answers, which would stop every later run."""

    def text_for_messages(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart("Dạ em ghi rồi ạ")]) if is_zalo(info) else answer(messages, info)

    run(api, FunctionModel(text_for_messages))

    printed = capsys.readouterr().out.splitlines()
    assert [p for p in printed[7:] if p.startswith("no usable")] == ["no usable answer: UnexpectedModelBehavior"] * 4
    assert inboxes_are_empty(api)


def test_an_event_of_a_type_the_agent_does_not_read_is_printed_and_removed(
    api: FakeEventQueueApi, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given an event of an unknown type at the head of an inbox, when the worker runs, then it gets "no usable answer"
    and the events behind it are still decided: protects the inbox from an event that would stop every later run."""
    unknown = events_of(SAMPLE)[0] | {"id": "unknown", "type": "intake.fax.page.v1"}
    api.queues["inbox.voice"].insert(0, {"seq": 0, "lease": None, "event": unknown})

    run(api, FunctionModel(answer))

    printed = capsys.readouterr().out.splitlines()
    assert printed[0] == "no usable answer: ValueError"
    assert printed[1].startswith("kitchen_command: customer='Mai' op=total qty=4 -> stored")
    assert inboxes_are_empty(api)


def test_an_event_whose_handling_fails_stays_in_the_queue(api: FakeEventQueueApi) -> None:
    """Given a model that cannot be asked (here it raises; for real, Ollama is down), when the worker runs, then it
    stops and the event it was on is not removed: protects a chef's command from being lost because of an outage."""

    def fail(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise RuntimeError("the model is down")

    waiting = len(api.queues["inbox.voice"])

    with pytest.raises(RuntimeError, match="the model is down"):
        run(api, FunctionModel(fail))

    assert len(api.queues["inbox.voice"]) == waiting


def test_an_event_whose_line_the_order_book_refuses_stays_in_the_queue() -> None:
    """Given an order book that refuses every line (for real, the Order API answers 422 or 500), when the worker runs,
    then it stops and the Zalo message it was on is not removed: protects an order from being acked before it is
    saved."""

    class Refusing(FakeOrderBook):
        def add_line(self, line: OrderLine) -> AppliedLine:
            raise RuntimeError("order book: HTTP 500")

    api = queue_of([ZALO])

    with pytest.raises(RuntimeError, match="HTTP 500"):
        run(api, FunctionModel(answer), Refusing())

    assert [row["event"]["id"] for row in api.queues["inbox.zalo"]] == [ZALO["id"]]


def test_a_line_the_order_book_answers_with_a_conflict_is_printed_and_removed(
    api: FakeEventQueueApi, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given an order book that answers every line with a conflict, when the worker runs, then each Zalo message is
    printed as a conflict and removed (preorder 6.7): protects the queue from a message that would stop every run."""

    class Conflicting(FakeOrderBook):
        def add_line(self, line: OrderLine) -> AppliedLine:
            return AppliedLine("conflict")

    run(api, FunctionModel(answer), Conflicting())

    assert any(p.endswith(" -> conflict") for p in capsys.readouterr().out.splitlines())
    assert inboxes_are_empty(api)


def test_an_answer_that_is_no_decision_is_not_carried_out(capsys: pytest.CaptureFixture[str]) -> None:
    """Given a model that answers in plain text instead of in the JSON schema, when the worker runs on a Zalo message,
    then the line is "no usable answer" with the kind of error only, no kind's handler is called, and the message is
    removed: protects against carrying out an answer that is no decision, and the customer's words from the printed
    line (Q-SEC-4)."""
    zalo = Recording(done=None)

    api = run_one(ZALO, TextPart("Dạ em ghi rồi ạ"), zalo)

    assert capsys.readouterr().out.splitlines() == ["no usable answer: UnexpectedModelBehavior", "no event"]
    assert zalo.decisions == []
    assert inboxes_are_empty(api)


def test_a_command_the_model_gives_no_usable_answer_to_is_still_passed_to_its_handler(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Given a model that answers a spoken command in plain text, when the worker runs, then the voice handler is told
    there is no answer, and what it did is printed (voice-commands 7.5): protects the chef from waiting for an answer
    that never comes."""
    voice = Recording("answered")

    api = run_one(SPOKEN, TextPart("Dạ"), Recording(), voice)

    assert (voice.unanswered, voice.decisions) == ([SPOKEN["id"]], [])
    assert capsys.readouterr().out.splitlines()[0] == "no usable answer: UnexpectedModelBehavior -> answered"
    assert inboxes_are_empty(api)
