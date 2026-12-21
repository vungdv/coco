from datetime import date

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant.turn import run_turn


@pytest.mark.parametrize(
    ("call", "printed"),
    [
        (
            ToolCallPart("record_order", {"op": "add", "qty": 2, "date": "2026-12-22"}),
            "record_order: op=add qty=2 date=2026-12-22 note=None multiple_orders=False\n",
        ),
        (ToolCallPart("ignore_message", {"reason": "thanks"}), "ignore_message: reason=thanks\n"),
    ],
)
def test_the_tool_the_model_calls_prints_once(
    call: ToolCallPart, printed: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given the model picks a tool, when the turn runs, then that tool prints and the model is asked only once:
    protects against tools the model cannot reach, and against a second paid request."""
    asked = 0

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal asked
        asked += 1
        assert [t.name for t in info.output_tools] == ["record_order", "ignore_message"]  # the prompt's names
        return ModelResponse(parts=[call])

    run_turn(FunctionModel(answer), "mai cho chị 2 phần", date(2026, 12, 21))

    assert capsys.readouterr().out == printed
    assert asked == 1
