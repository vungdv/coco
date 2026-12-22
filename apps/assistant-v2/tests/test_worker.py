from pathlib import Path

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant import worker
from assistant.adapters.event_queue import EventQueueClient
from assistant.event import CloudEvent
from assistant.handler import EventHandler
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


def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """The model's answer: an order for a Zalo message, a command for a spoken one."""
    if is_zalo(info):
        return ModelResponse(parts=[zalo_answer("record_order", op="add", qty=2, date="2026-12-30")])
    return ModelResponse(parts=[TextPart('{"tool": "kitchen_command", "customer": "Mai", "op": "total", "qty": 4}')])


def is_zalo(info: AgentInfo) -> bool:
    """Whether the turn reads a Zalo message: its instructions name the Zalo group."""
    return "Zalo group" in (info.instructions or "")


@pytest.fixture
def api() -> FakeEventQueueApi:
    """The sample events, each in its channel's inbox, behind a fake Event Queue API."""
    api = FakeEventQueueApi()
    for event in events_of(SAMPLE):
        api.publish("inbox.voice" if event["type"] == COMMAND_V1 else "inbox.zalo", event)
    return api


def run(api: FakeEventQueueApi, model: FunctionModel, order_book: FakeOrderBook | None = None) -> None:
    """Run the worker on the fake API, through the real queue client, with a handler on this model and order book."""
    with EventQueueClient(SUPABASE_URL, API_KEY, http=api.client()) as queue:
        handlers = {ORDER_MESSAGE_V1: ZaloHandler(order_book or FakeOrderBook()), COMMAND_V1: VoiceHandler()}
        worker.run(queue, EventHandler(model, handlers))


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_the_worker_prints_a_line_for_each_waiting_event_and_removes_it(
    api: FakeEventQueueApi, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given spoken commands and Zalo messages waiting in the queue, when the worker runs, then it prints one line for
    each, the spoken commands first, says which were blocked, and leaves the queue empty: protects against a run that
    decides and shows nothing, makes the chef wait behind messages, or hands the same event out again."""
    run(api, FunctionModel(answer))

    printed = capsys.readouterr().out.splitlines()
    assert len(printed) == len(events_of(SAMPLE))
    assert printed[:2] == ["kitchen_command: customer='Mai' op=total qty=4", "blocked: reason=name not said date=None"]
    assert printed[7] == (
        "record_order: op=add qty=2 date=2026-12-22 note=None multiple_orders=False"
        " -> stored: date=2026-12-22 total=2 op=add"
    )
    assert all(rows == [] for rows in api.queues.values())


def test_the_sample_events_are_events_the_agent_can_read() -> None:
    """Given the sample file in this repo, when each line is read as an event, then the agent can read every one, and
    both Zalo messages and spoken commands are there: protects the tests above against a sample the agent refuses."""
    events = [CloudEvent.model_validate(e) for e in events_of(SAMPLE)]

    assert all(question(e) for e in events)
    assert {e.type for e in events} == {ORDER_MESSAGE_V1, COMMAND_V1}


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
    assert all(rows == [] for rows in api.queues.values())


def test_an_event_of_a_type_the_agent_does_not_read_is_printed_and_removed(
    api: FakeEventQueueApi, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given an event of an unknown type at the head of an inbox, when the worker runs, then it gets "no usable answer"
    and the events behind it are still decided: protects the inbox from an event that would stop every later run."""
    unknown = events_of(SAMPLE)[0] | {"id": "unknown", "type": "intake.fax.page.v1"}
    api.queues["inbox.voice"].insert(0, {"seq": 0, "lease": None, "event": unknown})

    run(api, FunctionModel(answer))

    printed = capsys.readouterr().out.splitlines()
    assert printed[:2] == ["no usable answer: ValueError", "kitchen_command: customer='Mai' op=total qty=4"]
    assert all(rows == [] for rows in api.queues.values())


def test_an_event_whose_handling_fails_stays_in_the_queue(api: FakeEventQueueApi) -> None:
    """Given a model that cannot be asked (here it raises; for real, Ollama is down), when the worker runs, then it
    stops and the event it was on is not removed: protects a chef's command from being lost because of an outage."""

    def fail(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise RuntimeError("the model is down")

    waiting = len(api.queues["inbox.voice"])

    with pytest.raises(RuntimeError, match="the model is down"):
        run(api, FunctionModel(fail))

    assert len(api.queues["inbox.voice"]) == waiting


def test_an_event_whose_line_the_order_book_refuses_stays_in_the_queue(api: FakeEventQueueApi) -> None:
    """Given an order book that refuses every line (for real, the Order API answers 422 or 500), when the worker runs,
    then it stops and the Zalo message it was on is not removed: protects an order from being acked before it is
    saved."""

    class Refusing(FakeOrderBook):
        def add_line(self, line: OrderLine) -> AppliedLine:
            raise RuntimeError("order book: HTTP 500")

    waiting = len(api.queues["inbox.zalo"])

    with pytest.raises(RuntimeError, match="HTTP 500"):
        run(api, FunctionModel(answer), Refusing())

    assert len(api.queues["inbox.zalo"]) == waiting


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
    assert all(rows == [] for rows in api.queues.values())
