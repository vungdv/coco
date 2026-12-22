"""Live scores: layer 2 of the runtime evals (docs/architecture/agent-evals.md, "Layer 2: score").

Every turn gets a score for what its decision would do to the order book. The score is a rule, not a right answer, so it
needs no case. Pydantic Evals sends it in the background as the OpenTelemetry event `gen_ai.evaluation.result`, under
the turn's span, so it is on the event's trace. A score is a fixed label, never anyone's words (Q-SEC-4).
"""

from dataclasses import dataclass
from typing import Any, Literal

from pydantic_evals.evaluators import Evaluator, EvaluatorContext
from pydantic_evals.online import OnlineEvalConfig, OnlineEvaluator

from assistant.decision import Blocked, Decision, IgnoreMessage, KitchenCommand, NotACommand, RecordOrder

Outcome = Literal[
    "order", "note", "several orders", "ignored", "command", "not a command", "blocked", "no usable answer"
]


def outcome(decision: Decision | Exception) -> Outcome:
    """What the decision would do. An exception is a turn that raised, so nothing can be done."""
    match decision:
        case Exception():
            return "no usable answer"
        case RecordOrder(multiple_orders=True) | IgnoreMessage(reason="several"):
            return "several orders"  # staff must split them, as in the evals' graders
        case RecordOrder(op="note"):
            return "note"
        case RecordOrder():
            return "order"
        case IgnoreMessage():
            return "ignored"
        case KitchenCommand():
            return "command"
        case NotACommand():
            return "not a command"
        case Blocked():
            return "blocked"


@dataclass
class Scores(Evaluator[dict[str, Any], Decision | Exception, None]):
    """`outcome` for every turn, and `block_reason` for a turn the guard blocked."""

    def evaluate(self, ctx: EvaluatorContext[dict[str, Any], Decision | Exception, None]) -> dict[str, str]:
        scores: dict[str, str] = {"outcome": outcome(ctx.output)}
        if isinstance(ctx.output, Blocked):
            scores["block_reason"] = ctx.output.reason
        return scores


# include_baggage=False: an event carries nothing but its scores.
scored = OnlineEvalConfig(include_baggage=False).evaluate(
    OnlineEvaluator(evaluator=Scores()), target="order_assistant", msg_template="turn"
)
"""Opens the turn's span around the function it decorates, then scores what the function returned. A turn that fails
returns its error (assistant.turn)."""
