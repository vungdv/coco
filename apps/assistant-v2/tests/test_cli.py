from pathlib import Path

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from assistant import cli
from assistant.adapters.event_queue import EventQueueClient
from assistant.voice import COMMAND_V1
from tests.fake_event_queue import API_KEY, SUPABASE_URL, FakeEventQueueApi, events_of

SAMPLE = Path(__file__).resolve().parent / "data" / "input.jsonl"
COMMAND = TextPart('{"tool": "kitchen_command", "customer": "Mai", "op": "total", "qty": 4}')


# --- main scenario ----------------------------------------------------------------------------------------------------


def test_the_command_runs_the_worker_on_the_queue_and_model_it_makes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Given spoken commands waiting in the queue, when the command runs, then the model and queue it makes from its
    settings handle every one and the queue is left empty: protects against wiring that leaves out a part, so that
    each part passes its own tests and the command does nothing."""
    api = FakeEventQueueApi()
    for event in events_of(SAMPLE):
        if event["type"] == COMMAND_V1:
            api.publish("inbox.voice", event)

    def command(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[COMMAND])

    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
    monkeypatch.setattr(cli, "OpenAIChatModel", lambda *args, **kwargs: FunctionModel(command))
    monkeypatch.setattr(cli, "queue_from_env", lambda: EventQueueClient(SUPABASE_URL, API_KEY, http=api.client()))

    cli.main()

    assert capsys.readouterr().out.splitlines()[0] == "kitchen_command: customer='Mai' op=total qty=4"
    assert api.queues["inbox.voice"] == []


# --- error conditions -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("unset", ["SUPABASE_URL", "SUPABASE_API_KEY"])
def test_a_missing_supabase_setting_stops_the_command_and_names_it(monkeypatch: pytest.MonkeyPatch, unset: str) -> None:
    """Given one of the two Supabase settings unset, when the queue is made, then the command stops and names it:
    protects against a run that fails later with an unclear error."""
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    monkeypatch.setenv("SUPABASE_API_KEY", API_KEY)
    monkeypatch.delenv(unset)

    with pytest.raises(SystemExit, match=f"^set {unset}$"):
        cli.queue_from_env()
