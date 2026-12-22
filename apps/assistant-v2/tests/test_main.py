from pathlib import Path

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant import main
from assistant.main import INPUT, load_events
from assistant.prompt import ORDER_MESSAGE_V1
from assistant.turn import question
from assistant.voice_prompt import COMMAND_V1


def test_the_input_file_holds_events_the_agent_can_read() -> None:
    """Given the input file in this repo, when it is loaded, then the agent can read every line, and both Zalo
    messages and spoken commands are there: protects the command in the README against a sample the agent refuses."""
    events = list(load_events(Path(__file__).resolve().parents[1] / INPUT))

    assert all(question(e) for e in events)
    assert {e.type for e in events} == {ORDER_MESSAGE_V1, COMMAND_V1}


def test_events_are_loaded_in_the_order_of_the_file(tmp_path: Path) -> None:
    """Given two events and a blank last line, when the file is loaded, then both come in order: protects a change to
    an order from being handled before the order itself."""
    line = '{{"specversion":"1.0","id":"{}","source":"/s","type":"t"}}\n'
    path = tmp_path / "input.jsonl"
    path.write_text(line.format("first") + line.format("second") + "\n")

    assert [e.id for e in load_events(path)] == ["first", "second"]


def test_a_missing_input_file_is_an_error(tmp_path: Path) -> None:
    """Given no input file, when it is loaded, then it fails: protects against a run that silently does nothing."""
    with pytest.raises(FileNotFoundError):
        list(load_events(tmp_path / "input.jsonl"))


def test_the_command_prints_one_decision_for_each_event(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given the input file in this repo, when the command runs, then it prints one line for each event, in order, and
    says which were blocked: protects against a run that decides and shows nothing."""

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if info.output_tools:
            return ModelResponse(parts=[ToolCallPart("record_order", {"op": "add", "qty": 2, "date": "2026-12-30"})])
        command = '{"tool": "kitchen_command", "customer": "Mai", "op": "total", "qty": 4}'
        return ModelResponse(parts=[TextPart(command)])

    path = Path(__file__).resolve().parents[1] / INPUT
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    monkeypatch.setattr(main, "INPUT", path)
    monkeypatch.setattr(main, "OpenAIChatModel", lambda *args, **kwargs: FunctionModel(answer))

    main.main()

    printed = capsys.readouterr().out.splitlines()
    assert len(printed) == len(list(load_events(path)))
    assert printed[0] == "record_order: op=add qty=2 date=2026-12-22 note=None multiple_orders=False"
    assert printed[4:6] == ["kitchen_command: customer='Mai' op=total qty=4", "blocked: reason=name not said date=None"]
