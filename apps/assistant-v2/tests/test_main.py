from pathlib import Path

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant import main
from assistant.event import CloudEvent
from assistant.event_queue import EventQueue
from assistant.prompt import ORDER_MESSAGE_V1
from assistant.turn import question
from assistant.voice_prompt import COMMAND_V1
from tests.fake_event_queue import API_KEY, SUPABASE_URL, FakeEventQueueApi, events_of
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
def api(monkeypatch: pytest.MonkeyPatch) -> FakeEventQueueApi:
    """The sample events, each in its channel's inbox, behind a fake Event Queue API the command talks to."""
    api = FakeEventQueueApi()
    for event in events_of(SAMPLE):
        api.publish("inbox.voice" if event["type"] == COMMAND_V1 else "inbox.zalo", event)
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    monkeypatch.setattr(main, "queue_from_env", lambda: EventQueue(SUPABASE_URL, API_KEY, http=api.client()))
    return api


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_the_command_prints_a_decision_for_each_waiting_event_and_removes_it(
    api: FakeEventQueueApi, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given spoken commands and Zalo messages waiting in the queue, when the command runs, then it prints one line for
    each, the spoken commands first, says which were blocked, and leaves the queue empty: protects against a run that
    decides and shows nothing, makes the chef wait behind messages, or hands the same event out again."""
    monkeypatch.setattr(main, "OpenAIChatModel", lambda *args, **kwargs: FunctionModel(answer))

    main.main()

    printed = capsys.readouterr().out.splitlines()
    assert len(printed) == len(events_of(SAMPLE))
    assert printed[:2] == ["kitchen_command: customer='Mai' op=total qty=4", "blocked: reason=name not said date=None"]
    assert printed[7] == "record_order: op=add qty=2 date=2026-12-22 note=None multiple_orders=False"
    assert all(rows == [] for rows in api.queues.values())


def test_the_sample_events_are_events_the_agent_can_read() -> None:
    """Given the sample file in this repo, when each line is read as an event, then the agent can read every one, and
    both Zalo messages and spoken commands are there: protects the tests above against a sample the agent refuses."""
    events = [CloudEvent.model_validate(e) for e in events_of(SAMPLE)]

    assert all(question(e) for e in events)
    assert {e.type for e in events} == {ORDER_MESSAGE_V1, COMMAND_V1}


# --- error conditions -------------------------------------------------------------------------------------------------


def test_an_answer_that_is_no_decision_is_printed_and_the_run_goes_on(
    api: FakeEventQueueApi, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given a model that answers Zalo messages in plain text instead of in the JSON schema, when the command runs, then
    each gets "no usable answer" as the evals grade it, is removed, and the events behind it are still decided: protects
    the queue from a message the model never answers, which would stop every later run."""

    def text_for_messages(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart("Dạ em ghi rồi ạ")]) if is_zalo(info) else answer(messages, info)

    monkeypatch.setattr(main, "OpenAIChatModel", lambda *args, **kwargs: FunctionModel(text_for_messages))

    main.main()

    printed = capsys.readouterr().out.splitlines()
    assert printed[7:] == ["no usable answer: UnexpectedModelBehavior"] * 4
    assert all(rows == [] for rows in api.queues.values())


def test_an_event_of_a_type_the_agent_does_not_read_is_printed_and_removed(
    api: FakeEventQueueApi, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given an event of an unknown type at the head of an inbox, when the command runs, then it gets "no usable answer"
    and the events behind it are still decided: protects the inbox from an event that would stop every later run."""
    unknown = events_of(SAMPLE)[0] | {"id": "unknown", "type": "intake.fax.page.v1"}
    api.queues["inbox.voice"].insert(0, {"seq": 0, "lease": None, "event": unknown})
    monkeypatch.setattr(main, "OpenAIChatModel", lambda *args, **kwargs: FunctionModel(answer))

    main.main()

    printed = capsys.readouterr().out.splitlines()
    assert printed[:2] == ["no usable answer: ValueError", "kitchen_command: customer='Mai' op=total qty=4"]
    assert all(rows == [] for rows in api.queues.values())


def test_an_event_whose_turn_fails_stays_in_the_queue(api: FakeEventQueueApi, monkeypatch: pytest.MonkeyPatch) -> None:
    """Given a model that cannot be asked (here it raises; for real, Ollama is down), when the command runs, then it
    stops and the event it was on is not removed: protects a chef's command from being lost because of an outage."""

    def fail(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise RuntimeError("the model is down")

    monkeypatch.setattr(main, "OpenAIChatModel", lambda *args, **kwargs: FunctionModel(fail))
    waiting = len(api.queues["inbox.voice"])

    with pytest.raises(RuntimeError, match="the model is down"):
        main.main()

    assert len(api.queues["inbox.voice"]) == waiting


@pytest.mark.parametrize("unset", ["SUPABASE_URL", "SUPABASE_API_KEY"])
def test_a_missing_supabase_setting_stops_the_command_and_names_it(monkeypatch: pytest.MonkeyPatch, unset: str) -> None:
    """Given one of the two Supabase settings unset, when the queue is made, then the command stops and names it:
    protects against a run that fails later with an unclear error."""
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    monkeypatch.setenv("SUPABASE_API_KEY", API_KEY)
    monkeypatch.delenv(unset)

    with pytest.raises(SystemExit, match=f"^set {unset}$"):
        main.queue_from_env()
