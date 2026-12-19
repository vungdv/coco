"""The voice intent on the model runtime (ADR-0019 step 3): its answer type, and the same answers and rejects as
before. The model is Pydantic AI's `FunctionModel`, so the real agent runs. Each test names the risk."""

from __future__ import annotations

from datetime import datetime

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant.contracts.voice_command import Command
from assistant.events import VN_TZ
from assistant.order_assistant.status import IntentStatus
from assistant.order_assistant.voice import VoiceIntent
from assistant.order_assistant.voice.case import VoiceCase
from assistant.order_assistant.voice.prompt import SYSTEM_PROMPT, VOICE_QUERY, VoiceAnswer, parse_answer
from assistant.order_assistant.voice.types import Parsed
from assistant.shared.model_adapter import ModelInvalid, ModelRuntime, ModelSettings


def scripted(text: str):
    """The intent's use of the model through the real runtime: `read(transcript, timeout)` asks and reads the
    answer's shape."""
    seen: list = []

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append((info.instructions, messages, info.model_settings))
        return ModelResponse(parts=[TextPart(text)])

    runtime = ModelRuntime(ModelSettings("ollama", "qwen", 15), FunctionModel(answer))
    intent = VoiceIntent(runtime, IntentStatus("voice"))

    def read(transcript: str, timeout: float | None = None):
        case = VoiceCase(Command("c1", transcript, "2026-12-13", datetime(2026, 12, 13, tzinfo=VN_TZ)))
        request = intent.get_request(case)
        answer = intent.model.ask(request.query, request.instructions, request.prompt, timeout=timeout)
        return parse_answer(answer.model_dump(exclude_unset=True))

    return read, seen


def test_given_a_command_then_the_runtime_gives_the_same_parsed_command_as_before():
    """Risk: the answer type changes the name or the number the model wrote (step 3 exit: same accuracy)."""
    read, seen = scripted('{"tool": "kitchen_command", "customer": " Lê Hương ", "op": "total", "qty": 4}')
    assert read("Lê Hương, 4 suất", timeout=7) == Parsed("Lê Hương", "total", 4)
    ((instructions, messages, settings),) = seen
    assert instructions == SYSTEM_PROMPT and "Lê Hương, 4 suất" in str(messages)
    assert settings["timeout"] == 7 and settings["temperature"] == 0


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ('{"tool": "not_a_command", "reason": "several"}', "several"),
        ('{"tool": "not_a_command", "reason": "something else"}', "unclear"),
        ('{"tool": "not_a_command"}', "unclear"),
    ],
)
def test_given_no_command_then_the_reason_is_kept_or_unclear_as_before(text, want):
    """Risk: a strict answer type turns an odd reason into "invalid output" instead of "unclear" (V-reasons)."""
    assert scripted(text)[0]("x") == want


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        '{"tool": "kitchen_command", "customer": "Lan", "op": "set"}',
        '{"tool": "kitchen_command", "customer": "", "op": "add", "qty": 1}',
        '{"tool": "delete_everything"}',
    ],
)
def test_given_an_unusable_answer_then_it_is_invalid_and_never_asked_again(text):
    """Risk: the runtime asks the model a second time and acts on a different answer (rule 8)."""
    read, seen = scripted(text)
    with pytest.raises(ModelInvalid):
        read("x")
    assert len(seen) == 1


def test_given_the_voice_answer_type_then_it_has_no_place_for_the_days_customers():
    """Risk: the model is handed the customer list and "corrects" a misheard name to the wrong person (V4)."""
    assert VOICE_QUERY.answer_type is VoiceAnswer and VOICE_QUERY.name == "voice"
    assert set(VoiceAnswer.model_fields) == {"tool", "customer", "op", "qty", "reason"}
    assert "orders" not in SYSTEM_PROMPT.lower().replace("order screen", "")
