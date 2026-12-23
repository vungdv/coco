"""The test cases themselves, checked without a model."""

import re
import unicodedata

import pytest
import yaml

from assistant.turn import question
from evals.cases import CASES, SETS, load
from evals.graders import effect, result


def plain(words: str) -> str:
    """The words alone: no capitals, punctuation or emoji. Accents stay, because leaving them out is a test too."""
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFC", words).casefold()))


@pytest.mark.parametrize("name", SETS)
def test_the_agent_can_read_every_case(name: str) -> None:
    """Given a set, when its cases become events, then the agent can read each one: protects against a broken case
    that is counted as a mistake of the model."""
    cases = load(name).cases

    assert cases
    assert all(question(c.inputs.event()) for c in cases)
    assert len({plain(c.inputs.words) for c in cases}) == len(cases)


@pytest.mark.parametrize("name", SETS)
def test_the_prompt_quotes_no_case(name: str) -> None:
    """Given the prompt a case is sent with, when its quoted examples are compared with the case, then none is the
    same: protects against a score that shows memory instead of understanding."""
    quoted = []
    for case in load(name).cases:
        instructions, _ = question(case.inputs.event()).prompts(case.inputs.order_book())
        if plain(case.inputs.words) in {plain(q) for q in re.findall(r'"([^"]+)"', instructions)}:
            quoted.append(f"{case.name}: {case.inputs.words}")

    assert quoted == []


@pytest.mark.parametrize(
    ("tuning", "held_out"), [("zalo-messages", "zalo-held-out"), ("voice-commands", "voice-held-out")]
)
def test_no_held_out_case_is_also_a_tuning_case(tuning: str, held_out: str) -> None:
    """Given a held-out set, when it is compared with the set its prompt is tuned on, then no case is in both: protects
    the cases the prompt was never tuned on."""
    tuned_on, never_seen = ({plain(c.inputs.words) for c in load(name).cases} for name in (tuning, held_out))

    assert tuned_on & never_seen == set()


@pytest.mark.parametrize("name", SETS)
def test_every_key_of_a_right_answer_is_read(name: str) -> None:
    """Given a set's file, when it is loaded, then each key of a right answer is a field of the decision: protects
    against a misspelt key, which would be dropped and leave a wrong "right answer"."""
    raw = yaml.safe_load((CASES / f"{name}.yaml").read_text())["cases"]

    for written, case in zip(raw, load(name).cases, strict=True):
        assert case.metadata is not None
        answers = [written["expected_output"], *written["metadata"].get("also_right", [])]
        for keys, answer in zip(answers, (case.expected_output, *case.metadata.also_right), strict=True):
            assert keys == {k: getattr(answer, k, "no such field") for k in keys}


@pytest.mark.parametrize("name", SETS)
def test_every_right_answer_is_graded_right(name: str) -> None:
    """Given each right answer of a case, when it is graded, then it is right: protects against a case nobody can
    pass."""
    for case in load(name).cases:
        assert case.metadata is not None
        right = [effect(a, case.inputs.day) for a in (case.expected_output, *case.metadata.also_right) if a]
        assert [result(a, right) for a in right] == ["right"] * len(right), case.name
