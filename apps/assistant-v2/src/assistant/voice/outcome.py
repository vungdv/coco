"""The Assistant's answer to a spoken command: an `assistant.order.outcome.v1` event for the chef's own reply queue,
which the board reads (apps/web/src/lib/voiceReply.ts; docs/specs/voice-commands/2.design.md, "Outcomes").

It may hold a customer's name, for the chef's screen only. So it is never printed or logged (Q-SEC-4)."""

from dataclasses import dataclass, field
from typing import Any, Literal

from assistant.event import CloudEvent
from assistant.order_book import AppliedLine, OrderLine

OUTCOME_V1 = "assistant.order.outcome.v1"

Error = Literal[
    "not_understood",
    "not_found",
    "ambiguous",
    "no_open_order",
    "order_api_error",
    "assistant_error",
    "result_unknown",
]


@dataclass(frozen=True)
class Done:
    """The line is in the order book."""

    line: OrderLine = field(repr=False)
    applied: AppliedLine

    def __str__(self) -> str:
        return "done"

    def data(self) -> dict[str, Any]:
        result = {
            "op": self.applied.op,
            "order_id": self.applied.order_id,
            "customer_name": self.line.customer_name,
            "quantity": self.applied.total,
            "delta": self.applied.change,
        }
        return {"status": "done", "reason": "", "order_id": self.applied.order_id, "result": result}


@dataclass(frozen=True)
class Failed:
    """No order changed, or, for `result_unknown`, one may have: the chef must check."""

    error: Error
    detail: str = field(default="", repr=False)  # a fixed reason, or the spoken name
    candidates: tuple[str, ...] = field(default=(), repr=False)  # the customers an ambiguous name matches

    def __str__(self) -> str:
        return f"failed: {self.error}"

    def data(self) -> dict[str, Any]:
        result: dict[str, Any] = {"error": self.error}
        if self.detail:
            result["detail"] = self.detail
        if self.candidates:
            result["candidates"] = list(self.candidates)
        return {"status": "failed", "reason": self.error, "order_id": None, "result": result}


Outcome = Done | Failed


def outcome_event(command: CloudEvent, outcome: Outcome) -> CloudEvent:
    """The answer to this command, in its trace. Its id comes from the command's, so a repeated answer shows as one."""
    return CloudEvent(
        specversion="1.0",
        id=f"{command.source}|{command.id}",
        source="/assistant",
        type=OUTCOME_V1,
        subject=command.id,
        traceparent=command.traceparent,
        data={"channel": "voice", "sent_at": command.time.isoformat() if command.time else None} | outcome.data(),
    )
