from datetime import date

import pytest
from pydantic_ai.exceptions import UnexpectedModelBehavior

from assistant.decision import Blocked, Decision, IgnoreMessage, KitchenCommand, NotACommand, RecordOrder
from assistant.telemetry.scores import Outcome, outcome


@pytest.mark.parametrize(
    ("decision", "label"),
    [
        (RecordOrder(op="add", qty=2, date=date(2026, 12, 22)), "order"),
        (RecordOrder(op="cancel"), "order"),
        (RecordOrder(op="note", note="ít cơm"), "note"),
        (RecordOrder(op="add", qty=2, multiple_orders=True), "several orders"),
        (IgnoreMessage(reason="several"), "several orders"),
        (IgnoreMessage(reason="thanks"), "ignored"),
        (KitchenCommand(customer="Mai", op="add", qty=2), "command"),
        (NotACommand(reason="unclear"), "not a command"),
        (Blocked("past day", date(2026, 12, 1)), "blocked"),
        (UnexpectedModelBehavior("no tool"), "no usable answer"),
    ],
)
def test_each_decision_is_scored_by_what_it_would_do(decision: Decision | Exception, label: Outcome) -> None:
    """Given a decision, or the error of a turn that failed, when it is scored, then the label says what would happen
    to the order book: protects the counts on the dashboard. Several orders in one message are counted apart however
    the model says it, because staff must split them."""
    assert outcome(decision) == label
