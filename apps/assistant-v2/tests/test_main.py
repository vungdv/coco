from pathlib import Path

import pytest

from assistant.main import INPUT, load_events
from assistant.prompt import MESSAGE_V1
from assistant.turn import question
from assistant.voice_prompt import COMMAND_V1


def test_the_input_file_holds_events_the_agent_can_read() -> None:
    """Given the input file in this repo, when it is loaded, then the agent can read every line, and both Zalo
    messages and spoken commands are there: protects the command in the README against a sample the agent refuses."""
    events = list(load_events(Path(__file__).resolve().parents[1] / INPUT))

    assert all(question(e) for e in events)
    assert {e.type for e in events} == {MESSAGE_V1, COMMAND_V1}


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
