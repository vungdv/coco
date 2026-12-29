from datetime import date, datetime

import pytest

from assistant.decision import Decision, IgnoreMessage, KitchenCommand, NotACommand, RecordOrder
from assistant.preorder import prompt
from evals.accepted import Accepted, Answered, decision_code, fingerprint
from evals.cases import About, Answer, Cases, NoUsableAnswer, SpokenCommand, ZaloMessage, load
from evals.compare import compare, render

MESSAGE = ZaloMessage("mai 2 phần", datetime.fromisoformat("2026-11-23T09:15:00+07:00"))
RIGHT = RecordOrder(op="add", qty=2, date=date(2026, 11, 24))
WRONG = RecordOrder(op="add", qty=3, date=date(2026, 11, 24))
MISSED = IgnoreMessage(reason="chat")
FAILED = NoUsableAnswer("UnexpectedModelBehavior")


def cases(right: Decision = RIGHT) -> Cases:
    found = Cases(name="one", cases=[])
    found.add_case(name="a", inputs=MESSAGE, expected_output=right, metadata=About(tags=[]))
    return found


def answered(answer: Answer, inputs: ZaloMessage = MESSAGE, name: str = "a") -> Accepted:
    return Accepted("model", "asked", {name: Answered(inputs, answer)})


@pytest.mark.parametrize(
    ("before", "now", "kind"),
    [
        (RIGHT, WRONG, "**new wrong action**"),
        (MISSED, WRONG, "**new wrong action**"),
        (RIGHT, MISSED, "broken"),
        (MISSED, FAILED, "changed"),
        (WRONG, MISSED, "changed"),
        (WRONG, RIGHT, "fixed"),
    ],
)
def test_a_change_is_named_by_what_it_does_to_orders(before: Answer, now: Answer, kind: str) -> None:
    """Given two answers to a case with different results, when they are compared, then the change says whether an order
    would now be wrong: protects against a wrong action that is listed as an ordinary change."""
    found = compare(cases(), answered(before), answered(now))

    assert [change.kind for change in found.changes] == [kind]
    assert found.new_wrong_actions == (kind == "**new wrong action**")


def test_a_wrong_action_that_was_accepted_before_is_not_new() -> None:
    """Given a case that was already a wrong action, when it still is, then nothing changed: protects against a check
    that can never pass while old mistakes wait to be fixed."""
    assert compare(cases(), answered(WRONG), answered(WRONG)).changes == []


def test_a_corrected_right_answer_is_not_a_change_in_the_model() -> None:
    """Given a case whose right answer a person corrected, when the model answers as before, then nothing changed:
    protects against blaming the model for a mistake in the case."""
    assert compare(cases(right=WRONG), answered(RIGHT), answered(RIGHT)).changes == []


def test_a_case_in_other_words_has_nothing_to_compare_with() -> None:
    """Given a case whose words changed, when results are compared, then it is listed with its result: protects against
    comparing answers to two different messages, and against a new failing case that nobody sees."""
    earlier = answered(RIGHT, ZaloMessage("mai 3 phần", MESSAGE.written))

    found = compare(cases(), earlier, answered(WRONG))

    assert found.changes == []
    assert "Nothing to compare with: a (wrong action)" in render("one", found)


def test_a_removed_case_is_listed() -> None:
    """Given a case that is gone, when results are compared, then it is named: protects against passing the check by
    deleting the case that fails."""
    before = Accepted("model", "asked", {**answered(RIGHT).answers, **answered(WRONG, name="hard").answers})

    assert "Removed: hard" in render("one", compare(cases(), before, answered(RIGHT)))


@pytest.mark.parametrize(
    "answer",
    [
        RIGHT,
        RecordOrder(op="note", multiple_orders=True),
        IgnoreMessage(reason="several"),
        KitchenCommand(customer="Mai", op="total", qty=4),
        NotACommand(reason="several"),
        FAILED,
    ],
    ids=lambda answer: type(answer).__name__,
)
def test_an_accepted_answer_is_read_back_the_same(answer: Answer) -> None:
    """Given any kind of answer, when it is saved and read, then it is the same: protects against a comparison with an
    answer the model never gave."""
    spoken = isinstance(answer, KitchenCommand | NotACommand)
    result = Accepted("m", "asked", {"a": Answered(SpokenCommand("Mai 4 suất") if spoken else MESSAGE, answer)})

    assert Accepted.parse(result.dump()) == result


def test_the_words_of_a_note_are_not_saved() -> None:
    """Given a note, when it is saved, then its words are left out: they are not graded, and would show a difference
    between two results that are the same."""
    noted = answered(RecordOrder(op="note", note="ít cơm"))

    assert Accepted.parse(noted.dump()) == answered(RecordOrder(op="note"))


def test_the_fingerprint_changes_with_what_the_model_is_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Given a set, when the prompt or a case changes, then so does its fingerprint, and otherwise it stays: protects
    against releasing a prompt that was never tried."""
    before = fingerprint(load("zalo-held-out"))
    assert fingerprint(load("zalo-held-out")) == before

    fewer = load("zalo-held-out")
    fewer.cases.pop()
    assert fingerprint(fewer) != before

    monkeypatch.setattr(prompt, "system_prompt", lambda event, orders: "Read this message.")
    assert fingerprint(load("zalo-held-out")) != before


def test_the_code_that_carries_out_a_decision_is_not_in_the_fingerprint() -> None:
    """Given the modules that save a decision once it is made, when the fingerprint is taken, then they are not in it,
    and the guards and prompts are: protects a fix to how a line is saved from failing CI until the model is asked
    again, and still asks again when the code that decides changes."""
    hashed = {f"{path.parent.name}/{path.name}" for path in decision_code()}

    assert hashed.isdisjoint({"preorder/handler.py", "preorder/lines.py"})
    assert hashed.isdisjoint({f"voice/{name}.py" for name in ("command", "handler", "lines", "names", "outcome")})
    assert {
        "preorder/guard.py",
        "preorder/prompt.py",
        "preorder/question.py",
        "voice/guard.py",
        "voice/question.py",
        "vietnamese/words.py",
    } <= hashed
