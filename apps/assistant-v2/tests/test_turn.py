import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant.event import CloudEvent
from assistant.turn import run_turn

EXAMPLES = Path(__file__).resolve().parents[2] / "zalo-reader" / "contracts" / "examples"
IGNORE = ToolCallPart("ignore_message", {"reason": "chat"})


def example(name: str, **changes: Any) -> CloudEvent:
    """An example event the Zalo reader publishes, with some attributes changed."""
    return CloudEvent.model_validate(json.loads((EXAMPLES / f"{name}.json").read_text()) | changes)


class ScriptedModel:
    """Answers every request with one tool call, and keeps what it was asked."""

    def __init__(self, call: ToolCallPart) -> None:
        self.call = call
        self.requests: list[tuple[str, str, list[str]]] = []  # instructions, user prompt, tool names
        self.model = FunctionModel(self._answer)

    def _answer(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        (request,) = messages
        assert isinstance(request, ModelRequest)
        (prompt,) = [p.content for p in request.parts if isinstance(p, UserPromptPart)]
        self.requests.append((info.instructions or "", str(prompt), [t.name for t in info.output_tools]))
        return ModelResponse(parts=[self.call])


@pytest.mark.parametrize(
    ("call", "printed"),
    [
        (
            ToolCallPart("record_order", {"op": "add", "qty": 2, "date": "2026-12-14"}),
            "record_order: op=add qty=2 date=2026-12-14 note=None multiple_orders=False\n",
        ),
        (ToolCallPart("ignore_message", {"reason": "thanks"}), "ignore_message: reason=thanks\n"),
    ],
)
def test_the_tool_the_model_calls_prints_once(
    call: ToolCallPart, printed: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given the model picks a tool, when the turn runs, then that tool prints and the model is asked only once:
    protects against tools the model cannot reach, and against a second paid request."""
    scripted = ScriptedModel(call)

    run_turn(scripted.model, example("message"))

    assert capsys.readouterr().out == printed
    ((_, _, tools),) = scripted.requests
    assert tools == ["record_order", "ignore_message"]  # the prompt's names


def test_the_model_is_given_the_events_text_and_nothing_about_the_sender() -> None:
    """Given an event the Zalo reader publishes, when the turn runs, then the model reads its text only: protects the
    contract with the reader, and the customer's name and ids, which the model does not need."""
    scripted = ScriptedModel(IGNORE)

    run_turn(scripted.model, example("message"))

    ((instructions, prompt, _),) = scripted.requests
    assert prompt == "MESSAGE (data):\n<<<\nmai 2 phần\n>>>"
    for private in ("zalo:42", "g8209", "Mai"):
        assert private not in instructions + prompt


def test_day_words_count_from_the_day_in_vietnam_the_message_was_sent() -> None:
    """Given a message sent at 01:00 in Vietnam, written in UTC as the day before, when the turn runs, then "today" is
    the day in Vietnam: protects against orders for the wrong day, also when an event waited in the queue."""
    scripted = ScriptedModel(IGNORE)

    run_turn(scripted.model, example("message", time="2026-12-20T18:00:00Z"))

    ((instructions, _, _),) = scripted.requests
    assert "The message was written on 2026-12-21 (thứ hai)" in instructions


@pytest.mark.parametrize(
    "event",
    [
        example("reader-state-ready"),
        example("message", time=None),
        example("message", data={"sender": "Mai"}),
    ],
    ids=["another type", "no time", "no text"],
)
def test_an_event_that_is_not_a_zalo_message_never_reaches_the_model(event: CloudEvent) -> None:
    """Given an event the agent cannot read, when the turn runs, then it fails before the model is asked: protects
    against an order made from something no customer wrote."""
    scripted = ScriptedModel(IGNORE)

    with pytest.raises(ValueError, match="intake.zalo.message.v1"):
        run_turn(scripted.model, event)

    assert scripted.requests == []


def test_an_attribute_the_envelope_does_not_name_is_kept() -> None:
    """Given an event with an extension we do not know, when it is read, then the extension is still there: protects
    against losing what CloudEvents 1.0 asks us to pass on."""
    assert example("message", tracestate="a=b").model_dump()["tracestate"] == "a=b"


@pytest.mark.parametrize("changes", [{"specversion": "0.3"}, {"id": ""}, {"time": "2026-12-21T09:30:00"}])
def test_a_malformed_envelope_is_refused_without_quoting_the_message(changes: dict[str, str]) -> None:
    """Given an event that is not valid CloudEvents 1.0, or whose time has no zone, when it is read, then it is refused
    and the error does not hold the customer's words: protects Q-SEC-4 in a printed error."""
    with pytest.raises(ValidationError) as refused:
        example("message", **changes)

    assert "mai 2 phần" not in str(refused.value)
